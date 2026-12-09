"""Pipeline Vision OCR ngoại tuyến (RapidOCR ONNX + AsterNet Vietnamese ONNX + OpenCV) cho Task 128–129.

Kiến trúc 2 tầng thuần CPU ONNX (không yêu cầu CUDA, không cần PyTorch):
- **Detection**: ``RapidOCR`` (``ch_PP-OCRv4_det_infer.onnx``) tìm vùng chữ và giữ tọa độ dòng/cột.
- **Vietnamese Recognition (ưu tiên khi có model cục bộ)**: ``AsterNet v1.0 ONNX`` (MIT License,
  ``vocab.json`` 227 ký tự đầy đủ tiếng Việt có dấu Unicode NFC, mặc định đặt tại
  ``storage/ocr_models/asternet/`` hoặc cấu hình qua biến ``RECON_OCR_VI_MODEL_DIR``).
- **Fallback an toàn**: nếu máy chưa tải bộ model tiếng Việt, tự dùng bộ recognition mặc định của
  ``RapidOCR`` và gắn cảnh báo kèm lệnh CLI ``uv run python -m app.cli download-ocr-vi-model``.
"""

from __future__ import annotations

import base64
import json
import os
import threading
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pymupdf

from app.core.config import get_settings
from app.schemas.ocr import OcrSourceKind

_MAX_SCAN_PAGES = 20
_MAX_B64_PAGES = 5
_RENDER_DPI = 250.0
_DESKEW_MIN_ANGLE = 0.5
_DESKEW_MAX_ANGLE = 15.0
_CROP_PAD_PX = 3
_ASTERNET_INPUT_H = 32
_ASTERNET_MIN_W = 32
_ASTERNET_MAX_W = 1600

ASTERNET_HF_BASE_URL = "https://huggingface.co/asterxlabs/asternet-vietnamese-ocr/resolve/main"
ASTERNET_MODEL_FILES: tuple[str, ...] = ("asternet.onnx", "vocab.json", "config.json")

_RAPIDOCR_LOCK = threading.Lock()
_RAPIDOCR_ENGINE: Any = None

_VI_REC_LOCK = threading.Lock()
_VI_REC_INITIALIZED = False
_VI_REC_ENGINE: _VietnameseOnnxRecognizer | None = None


@dataclass(frozen=True)
class VisionOcrOutput:
    """Kết quả nhận dạng ký tự từ ảnh hoặc PDF scan."""

    raw_text: str
    page_count: int
    page_images_b64: list[str] = field(default_factory=list)
    avg_confidence: Decimal = Decimal("0")
    warnings: list[str] = field(default_factory=list)
    rec_engine: str = "rapidocr-default"


@dataclass(frozen=True)
class _TextBox:
    x_min: float
    x_max: float
    y_min: float
    y_max: float
    y_center: float
    height: float
    text: str
    score: float


def resolve_vi_ocr_model_dir() -> Path:
    """Xác định thư mục chứa model nhận dạng tiếng Việt ONNX (không hardcode tuyệt đối)."""
    env_dir = (os.environ.get("RECON_OCR_VI_MODEL_DIR") or "").strip()
    if env_dir:
        return Path(env_dir)
    try:
        storage_dir = get_settings().storage_dir
    except Exception:
        storage_dir = Path("storage")
    return storage_dir / "ocr_models" / "asternet"


def reset_vi_recognizer_cache() -> None:
    """Xóa cache singleton recognizer tiếng Việt (phục vụ kiểm thử hoặc sau khi tải model mới)."""
    global _VI_REC_INITIALIZED, _VI_REC_ENGINE
    with _VI_REC_LOCK:
        _VI_REC_INITIALIZED = False
        _VI_REC_ENGINE = None


def _auto_polarity_rgb(rgb: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
    """Đảo cực sáng/tối theo đặc tả AsterNet nếu vùng chữ sáng nằm trên nền đậm."""
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY) if rgb.ndim == 3 else rgb
    h, w = gray.shape[:2]
    if h < 6 or w < 6:
        return rgb
    border = np.concatenate([gray[0, :], gray[-1, :], gray[:, 0], gray[:, -1]])
    center = gray[max(1, h // 6) : max(2, h - h // 6), max(1, w // 10) : max(2, w - w // 10)]
    if center.size == 0 or border.size == 0:
        return rgb
    med_border = float(np.median(border))
    delta_bright = float(np.percentile(center, 90)) - med_border
    delta_dark = med_border - float(np.percentile(center, 10))
    if delta_bright > delta_dark and delta_bright > 20.0:
        return np.asarray(255 - rgb, dtype=np.uint8)
    return rgb


def _ctc_greedy_decode(log_probs_2d: np.ndarray[Any, Any], vocab: list[str]) -> tuple[str, float]:
    """Giải mã greedy CTC từ ma trận ``(T, num_classes)`` trả về chuỗi Unicode NFC và độ tin cậy."""
    if log_probs_2d.ndim != 2 or log_probs_2d.shape[0] == 0:
        return "", 0.0
    ids = log_probs_2d.argmax(axis=1)
    max_lp = log_probs_2d.max(axis=1)
    chars: list[str] = []
    probs: list[float] = []
    prev = 0
    vocab_len = len(vocab)
    for idx_val, lp_val in zip(ids, max_lp, strict=False):
        cur = int(idx_val)
        if cur != 0 and cur != prev and 0 <= cur < vocab_len:
            chars.append(vocab[cur])
            prob = float(np.exp(min(0.0, float(lp_val))))
            probs.append(max(0.0, min(1.0, prob)))
        prev = cur
    text = unicodedata.normalize("NFC", "".join(chars)).strip()
    score = float(sum(probs) / len(probs)) if probs else 0.0
    return text, score


class _VietnameseOnnxRecognizer:
    """Bộ nhận dạng chữ tiếng Việt có dấu thuần CPU ONNX (AsterNet v1.0, MIT License)."""

    def __init__(self, model_path: Path, vocab_path: Path) -> None:
        import onnxruntime as ort

        raw_vocab = json.loads(vocab_path.read_text(encoding="utf-8"))
        chars = raw_vocab.get("chars") if isinstance(raw_vocab, dict) else raw_vocab
        if not isinstance(chars, list) or len(chars) < 50:
            raise ValueError(f"Tệp vocab không hợp lệ tại {vocab_path}")
        self.vocab: list[str] = [str(c) for c in chars]
        self.session = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
        self.input_name = self.session.get_inputs()[0].name

    def recognize_crop(self, bgr_crop: np.ndarray[Any, Any]) -> tuple[str, float]:
        if bgr_crop is None or bgr_crop.size == 0:
            return "", 0.0
        rgb = cv2.cvtColor(bgr_crop, cv2.COLOR_BGR2RGB) if bgr_crop.ndim == 3 else cv2.cvtColor(bgr_crop, cv2.COLOR_GRAY2RGB)
        rgb = _auto_polarity_rgb(rgb)
        h, w = rgb.shape[:2]
        if h <= 0 or w <= 0:
            return "", 0.0
        target_w = int(round(_ASTERNET_INPUT_H * (w / float(h))))
        target_w = max(_ASTERNET_MIN_W, min(_ASTERNET_MAX_W, target_w))
        interp = cv2.INTER_AREA if h > _ASTERNET_INPUT_H else cv2.INTER_CUBIC
        resized = cv2.resize(rgb, (target_w, _ASTERNET_INPUT_H), interpolation=interp)
        tensor = (resized.astype(np.float32) / 255.0).transpose(2, 0, 1)[None, ...]
        outputs = self.session.run(None, {self.input_name: tensor})
        raw_lp = np.asarray(outputs[0], dtype=np.float32)
        if raw_lp.ndim == 3:
            lp_2d = raw_lp[:, 0, :]
        else:
            lp_2d = raw_lp
        return _ctc_greedy_decode(lp_2d, self.vocab)


def _get_vi_recognizer() -> _VietnameseOnnxRecognizer | None:
    """Lazy singleton nạp AsterNet Vietnamese ONNX nếu đã có sẵn trên ổ đĩa."""
    global _VI_REC_INITIALIZED, _VI_REC_ENGINE
    if _VI_REC_INITIALIZED:
        return _VI_REC_ENGINE
    with _VI_REC_LOCK:
        if not _VI_REC_INITIALIZED:
            model_dir = resolve_vi_ocr_model_dir()
            model_path = model_dir / "asternet.onnx"
            vocab_path = model_dir / "vocab.json"
            if model_path.is_file() and vocab_path.is_file():
                try:
                    _VI_REC_ENGINE = _VietnameseOnnxRecognizer(model_path, vocab_path)
                except Exception:
                    _VI_REC_ENGINE = None
            else:
                _VI_REC_ENGINE = None
            _VI_REC_INITIALIZED = True
    return _VI_REC_ENGINE


def _get_rapidocr_engine() -> Any:
    """Lazy singleton khởi tạo RapidOCR ONNX chạy thuần CPU."""
    global _RAPIDOCR_ENGINE
    if _RAPIDOCR_ENGINE is not None:
        return _RAPIDOCR_ENGINE
    with _RAPIDOCR_LOCK:
        if _RAPIDOCR_ENGINE is None:
            from rapidocr_onnxruntime import RapidOCR

            _RAPIDOCR_ENGINE = RapidOCR()
    return _RAPIDOCR_ENGINE


def _estimate_skew_angle(gray: np.ndarray[Any, Any]) -> float:
    """Ước lượng góc nghiêng văn bản bằng minAreaRect trên pixel chữ."""
    _, thresh = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    coords = np.column_stack(np.where(thresh > 0))
    if coords.shape[0] < 100:
        return 0.0
    # OpenCV minAreaRect dùng hệ (x, y) nên đảo trục từ (row, col) -> (col, row)
    pts = coords[:, ::-1].astype(np.float32)
    rect = cv2.minAreaRect(pts)
    angle = float(rect[-1])
    if angle < -45.0:
        angle = 90.0 + angle
    elif angle > 45.0:
        angle = angle - 90.0
    return angle


def _preprocess_image(bgr: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
    """Tiền xử lý ảnh nhẹ: chuyển xám, khử nhiễu nhẹ và cân nghiêng (0.5°..15°)."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY) if bgr.ndim == 3 else bgr
    denoised = cv2.bilateralFilter(gray, d=5, sigmaColor=40, sigmaSpace=40)

    angle = _estimate_skew_angle(denoised)
    if _DESKEW_MIN_ANGLE <= abs(angle) <= _DESKEW_MAX_ANGLE:
        h, w = denoised.shape[:2]
        center = (w / 2.0, h / 2.0)
        rot_mat = cv2.getRotationMatrix2D(center, angle, 1.0)
        denoised = cv2.warpAffine(
            denoised,
            rot_mat,
            (w, h),
            flags=cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(255, 255, 255),
        )

    # RapidOCR nhận ảnh 3 kênh BGR ổn định nhất
    return cv2.cvtColor(denoised, cv2.COLOR_GRAY2BGR)


def _crop_quad_padded(img: np.ndarray[Any, Any], quad: Any, pad: int = _CROP_PAD_PX) -> np.ndarray[Any, Any]:
    """Cắt vùng chữ theo quad kèm đệm biên nhỏ để bảo toàn dấu thanh tiếng Việt ở đầu/chân chữ."""
    pts = np.asarray(quad, dtype=np.float32)
    h_img, w_img = img.shape[:2]
    x_min = max(0, int(np.floor(float(pts[:, 0].min()))) - pad)
    y_min = max(0, int(np.floor(float(pts[:, 1].min()))) - pad)
    x_max = min(w_img, int(np.ceil(float(pts[:, 0].max()))) + pad)
    y_max = min(h_img, int(np.ceil(float(pts[:, 1].max()))) + pad)
    if x_max <= x_min or y_max <= y_min:
        return np.empty((0, 0, 3), dtype=np.uint8)
    return img[y_min:y_max, x_min:x_max]


def _reconstruct_layout(ocr_result: list[Any] | None) -> tuple[str, list[float]]:
    """Nhóm các bounding box theo hàng ngang (y) và sắp xếp trái -> phải (x)."""
    if not ocr_result:
        return "", []

    boxes: list[_TextBox] = []
    scores: list[float] = []
    for item in ocr_result:
        if not isinstance(item, (list, tuple)) or len(item) < 3:
            continue
        quad, raw_text, raw_score = item[0], item[1], item[2]
        text = unicodedata.normalize("NFC", str(raw_text)).strip()
        if not text:
            continue
        xs = [float(pt[0]) for pt in quad]
        ys = [float(pt[1]) for pt in quad]
        x_min, x_max = min(xs), max(xs)
        y_min, y_max = min(ys), max(ys)
        score = float(raw_score)
        scores.append(score)
        boxes.append(
            _TextBox(
                x_min=x_min,
                x_max=x_max,
                y_min=y_min,
                y_max=y_max,
                y_center=(y_min + y_max) / 2.0,
                height=max(y_max - y_min, 1.0),
                text=text,
                score=score,
            )
        )

    if not boxes:
        return "", []

    boxes.sort(key=lambda b: (b.y_center, b.x_min))

    visual_lines: list[list[_TextBox]] = []
    for box in boxes:
        placed = False
        if visual_lines:
            last_line = visual_lines[-1]
            avg_y = sum(b.y_center for b in last_line) / len(last_line)
            avg_h = sum(b.height for b in last_line) / len(last_line)
            tol = max(avg_h * 0.6, 8.0)
            if abs(box.y_center - avg_y) <= tol:
                last_line.append(box)
                placed = True
        if not placed:
            visual_lines.append([box])

    rendered_lines: list[str] = []
    for line_boxes in visual_lines:
        line_boxes.sort(key=lambda b: b.x_min)
        parts: list[str] = [line_boxes[0].text]
        for prev, curr in zip(line_boxes, line_boxes[1:], strict=False):
            gap = curr.x_min - prev.x_max
            avg_char_w = max((prev.x_max - prev.x_min) / max(len(prev.text), 1), 4.0)
            if gap > avg_char_w * 1.8:
                parts.append(" | ")
            else:
                parts.append(" ")
            parts.append(curr.text)
        rendered_lines.append("".join(parts))

    return "\n".join(rendered_lines), scores


def _encode_png_b64(bgr: np.ndarray[Any, Any]) -> str:
    ok, buf = cv2.imencode(".png", bgr)
    if not ok:
        return ""
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _load_pages_as_bgr(file_path: Path, source_kind: OcrSourceKind, warnings: list[str]) -> list[np.ndarray[Any, Any]]:
    if source_kind == "IMAGE":
        raw_bytes = file_path.read_bytes()
        arr = np.frombuffer(raw_bytes, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError(f"OCR_PARSE_FAILED: Không giải mã được tệp ảnh {file_path.name}.")
        return [img]

    if source_kind == "PDF_SCAN":
        pages: list[np.ndarray[Any, Any]] = []
        matrix = pymupdf.Matrix(_RENDER_DPI / 72.0, _RENDER_DPI / 72.0)  # type: ignore[no-untyped-call]
        with pymupdf.open(file_path) as doc:  # type: ignore[no-untyped-call]
            total = len(doc)
            if total > _MAX_SCAN_PAGES:
                warnings.append(
                    f"PDF scan có {total} trang, chỉ xử lý tối đa {_MAX_SCAN_PAGES} trang đầu để tránh quá tải bộ nhớ."
                )
            limit = min(total, _MAX_SCAN_PAGES)
            for idx in range(limit):
                pix = doc[idx].get_pixmap(matrix=matrix, alpha=False)
                rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                if pix.n == 3:
                    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                elif pix.n == 1:
                    bgr = cv2.cvtColor(rgb, cv2.COLOR_GRAY2BGR)
                else:
                    bgr = cv2.cvtColor(rgb[:, :, :3], cv2.COLOR_RGB2BGR)
                pages.append(bgr)
        return pages

    raise ValueError(f"OCR_FILE_UNSUPPORTED: run_vision_ocr chỉ hỗ trợ IMAGE hoặc PDF_SCAN, nhận {source_kind}.")


def run_vision_ocr(
    file_path: Path,
    source_kind: OcrSourceKind,
    *,
    include_images_b64: bool = False,
) -> VisionOcrOutput:
    """Chạy OCR ngoại tuyến trên ảnh hoặc PDF scan, ưu tiên nhận dạng tiếng Việt có dấu (AsterNet ONNX)."""
    warnings: list[str] = []
    pages_bgr = _load_pages_as_bgr(file_path, source_kind, warnings)
    engine = _get_rapidocr_engine()
    vi_rec = _get_vi_recognizer()

    rec_engine = "asternet-vi-onnx" if vi_rec is not None else "rapidocr-default"
    if vi_rec is None:
        warnings.append(
            "Chưa có mô hình OCR tiếng Việt có dấu (AsterNet ONNX); đang dùng RapidOCR mặc định. "
            "Chạy 'uv run python -m app.cli download-ocr-vi-model' để bật nhận dạng tiếng Việt đầy đủ dấu."
        )

    page_texts: list[str] = []
    all_scores: list[float] = []
    images_b64: list[str] = []

    for idx, bgr in enumerate(pages_bgr):
        processed = _preprocess_image(bgr)
        if vi_rec is not None:
            det_quads, _elapse = engine(processed, use_det=True, use_cls=False, use_rec=False)
            ocr_result: list[Any] = []
            for quad in det_quads or []:
                crop = _crop_quad_padded(processed, quad)
                txt, sc = vi_rec.recognize_crop(crop)
                if txt:
                    ocr_result.append([quad, txt, sc])
        else:
            ocr_result, _elapse = engine(processed)

        text, scores = _reconstruct_layout(ocr_result)
        if text:
            page_texts.append(text)
        all_scores.extend(scores)
        if include_images_b64 and idx < _MAX_B64_PAGES:
            encoded = _encode_png_b64(bgr)
            if encoded:
                images_b64.append(encoded)

    if all_scores:
        mean_dec = sum((Decimal(str(s)) for s in all_scores), Decimal("0")) / Decimal(len(all_scores))
        avg_confidence = mean_dec.quantize(Decimal("0.0001"))
    else:
        avg_confidence = Decimal("0")

    return VisionOcrOutput(
        raw_text="\n\n".join(page_texts),
        page_count=len(pages_bgr),
        page_images_b64=images_b64,
        avg_confidence=avg_confidence,
        warnings=warnings,
        rec_engine=rec_engine,
    )
