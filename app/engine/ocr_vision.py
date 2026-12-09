"""Pipeline Vision OCR ngoại tuyến (RapidOCR ONNX + OpenCV + Layout Reconstructor) cho Task 128.

Chạy thuần CPU ONNX (không yêu cầu CUDA), hỗ trợ ảnh chụp/scan và PDF ảnh quét
(render qua ``pymupdf`` ở 250 DPI, giới hạn 20 trang để tránh OOM).
"""

from __future__ import annotations

import base64
import threading
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pymupdf

from app.schemas.ocr import OcrSourceKind

_MAX_SCAN_PAGES = 20
_MAX_B64_PAGES = 5
_RENDER_DPI = 250.0
_DESKEW_MIN_ANGLE = 0.5
_DESKEW_MAX_ANGLE = 15.0

_RAPIDOCR_LOCK = threading.Lock()
_RAPIDOCR_ENGINE: Any = None


@dataclass(frozen=True)
class VisionOcrOutput:
    """Kết quả nhận dạng ký tự từ ảnh hoặc PDF scan."""

    raw_text: str
    page_count: int
    page_images_b64: list[str] = field(default_factory=list)
    avg_confidence: Decimal = Decimal("0")
    warnings: list[str] = field(default_factory=list)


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
        text = str(raw_text).strip()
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
            if gap > avg_char_w * 2.8:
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
    """Chạy RapidOCR ONNX trên ảnh hoặc PDF scan, trả về raw_text bảo toàn bố cục."""
    warnings: list[str] = []
    pages_bgr = _load_pages_as_bgr(file_path, source_kind, warnings)
    engine = _get_rapidocr_engine()

    page_texts: list[str] = []
    all_scores: list[float] = []
    images_b64: list[str] = []

    for idx, bgr in enumerate(pages_bgr):
        processed = _preprocess_image(bgr)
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
    )
