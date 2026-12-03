"""Các hàm dùng chung cho bộ công cụ Project Learning Memory V2."""

from __future__ import annotations

import fnmatch
import os
import re
import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_MEMORY_DIR = DEFAULT_REPO_ROOT / "docs" / "ai-memory"

DOMAIN_ID_RE = re.compile(r"^(UI|CSS|DB|API|SQL|E2E|SEC|PERF|ARCH)-\d{3}$")
CANDIDATE_ID_RE = re.compile(r"^CAND-(UI|CSS|DB|API|SQL|E2E|SEC|PERF|ARCH)-\d{3}$")
INCIDENT_ID_RE = re.compile(r"^INC-\d{8}-\d{3}$")

VALID_LESSON_STATUSES = frozenset(
    {
        "draft",
        "candidate",
        "active",
        "needs-revalidation",
        "stale",
        "superseded",
        "quarantined",
        "archived",
    }
)
VALID_INCIDENT_STATUSES = frozenset(
    {
        "investigating",
        "resolved",
        "closed-no-lesson",
        "promoted-to-lesson",
    }
)
VALID_SEVERITIES = frozenset({"low", "medium", "high", "critical"})

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "Connection string chứa thông tin xác thực",
        re.compile(
            r"(?:oracle|postgresql|postgres|mysql|mssql|mongodb|redis)(?:\+[a-z0-9]+)?://[^/\s:@<]+:[^@\s<>{]{3,}@",
            re.IGNORECASE,
        ),
    ),
    (
        "Private key block",
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    ),
    (
        "API key dạng sk- / ghp_ / AIza",
        re.compile(r"\b(?:sk-[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z\-_]{30,})\b"),
    ),
    (
        "Gán trực tiếp secret/password/token",
        re.compile(
            r"(?i)\b(?:password|passwd|api_key|apikey|access_token|secret_key|client_secret)\s*[:=]\s*['\"](?!<REDACTED>|\*+|changeme|example)[^'\"\s]{8,}['\"]"
        ),
    ),
)

PLACEHOLDER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("TODO/TBD placeholder", re.compile(r"\b(?:TODO|TBD|FIXME)\s*:")),
    ("Ngày mẫu YYYY-MM-DD", re.compile(r"\bYYYY-MM-DD\b")),
    ("ID mẫu DOMAIN-NNN", re.compile(r"\bDOMAIN-NNN\b")),
    ("Commit mẫu abc1234/def5678", re.compile(r"\b(?:abc1234|def5678)\b")),
)

TOKEN_RE = re.compile(r"[0-9a-zA-ZÀ-ỹ_./*-]{2,}")


def parse_markdown_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Tách YAML frontmatter và phần thân Markdown."""
    normalized = text.replace("\r\n", "\n")
    if not normalized.startswith("---\n"):
        raise ValueError("Thiếu khối YAML frontmatter mở đầu bằng `---`.")
    end_idx = normalized.find("\n---\n", 4)
    if end_idx == -1:
        if normalized.endswith("\n---"):
            end_idx = len(normalized) - 4
            body = ""
        else:
            raise ValueError("Thiếu dấu đóng `---` của YAML frontmatter.")
    else:
        body = normalized[end_idx + 5 :]

    raw_yaml = normalized[4:end_idx]
    loaded = yaml.safe_load(raw_yaml)
    if not isinstance(loaded, dict):
        raise ValueError("YAML frontmatter phải là một mapping (dict).")
    return loaded, body


def dump_markdown_frontmatter(meta: dict[str, Any], body: str) -> str:
    """Ghi lại YAML frontmatter và phần thân Markdown ổn định."""
    yaml_str = yaml.safe_dump(
        meta,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=100,
    ).strip()
    clean_body = body.lstrip("\n")
    return f"---\n{yaml_str}\n---\n\n{clean_body}"


def atomic_write_text(path: Path, content: str, allowed_root: Path) -> None:
    """Ghi file nguyên tử bằng file tạm + os.replace trong phạm vi được phép."""
    ensure_within_allowed(path, allowed_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    try:
        tmp_path.write_text(content, encoding="utf-8", newline="\n")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def ensure_within_allowed(path: Path, allowed_root: Path) -> None:
    """Chặn ghi ngoài thư mục `docs/ai-memory`."""
    resolved_target = path.resolve()
    resolved_root = allowed_root.resolve()
    try:
        resolved_target.relative_to(resolved_root)
    except ValueError as exc:
        raise PermissionError(
            f"Từ chối thao tác ngoài phạm vi cho phép ({resolved_root}): {resolved_target}"
        ) from exc


def extract_sections(body: str) -> dict[str, str]:
    """Tách các mục cấp 2 (`## Heading`) thành dict `{heading_lower: content}`."""
    sections: dict[str, list[str]] = {}
    current_heading: str | None = None
    for line in body.replace("\r\n", "\n").splitlines():
        if line.startswith("## "):
            current_heading = line[3:].strip().lower()
            sections.setdefault(current_heading, [])
        elif current_heading is not None:
            sections[current_heading].append(line)
    return {k: "\n".join(v).strip() for k, v in sections.items()}


def extract_bullets(section_text: str) -> list[str]:
    """Trích danh sách gạch đầu dòng trong một section."""
    items: list[str] = []
    for line in section_text.splitlines():
        stripped = line.strip()
        if stripped.startswith(("- ", "* ")):
            items.append(stripped[2:].strip())
    return items


def scan_secrets(text: str) -> list[str]:
    """Quét các mẫu dữ liệu nhạy cảm phổ biến."""
    findings: list[str] = []
    for label, pattern in SECRET_PATTERNS:
        match = pattern.search(text)
        if match:
            findings.append(f"Phát hiện nguy cơ lộ secret ({label})")
    return findings


def scan_placeholders(text: str) -> list[str]:
    """Quét các placeholder chưa hoàn thiện trong lesson active."""
    findings: list[str] = []
    for label, pattern in PLACEHOLDER_PATTERNS:
        if pattern.search(text):
            findings.append(f"Còn placeholder chưa hoàn tất ({label})")
    return findings


def tokenize(values: Sequence[str] | str) -> set[str]:
    """Tách từ khóa chuẩn hóa chữ thường cho so khớp deterministic."""
    if isinstance(values, str):
        raw = values
    else:
        raw = " ".join(str(v) for v in values)
    return {m.group(0).lower() for m in TOKEN_RE.finditer(raw)}


def jaccard_similarity(left: set[str], right: set[str]) -> float:
    """Hệ số tương đồng Jaccard trong đoạn [0.0, 1.0]."""
    if not left and not right:
        return 0.0
    union = left | right
    if not union:
        return 0.0
    return len(left & right) / len(union)


def path_matches_glob(rel_path: str, pattern: str) -> bool:
    """So khớp đường dẫn kiểu POSIX với glob có hỗ trợ `**`."""
    norm_path = rel_path.replace("\\", "/").strip("/")
    norm_pat = pattern.replace("\\", "/").strip("/")
    if norm_pat in ("*", "**", "**/*"):
        return True
    if norm_pat.endswith("/**"):
        prefix = norm_pat[:-3].rstrip("/")
        if norm_path == prefix or norm_path.startswith(prefix + "/"):
            return True
    return fnmatch.fnmatch(norm_path, norm_pat)


def scope_patterns_overlap(patterns_a: Sequence[str], patterns_b: Sequence[str]) -> float:
    """Tính độ chồng lấp giữa hai tập glob scope."""
    norm_a = [p.replace("\\", "/").strip("/") for p in patterns_a if p]
    norm_b = [p.replace("\\", "/").strip("/") for p in patterns_b if p]
    if not norm_a or not norm_b:
        return 0.0
    matches = 0
    for pa in norm_a:
        base_a = pa.removesuffix("/**").removesuffix("/*")
        if any(
            pa == pb
            or path_matches_glob(base_a, pb)
            or path_matches_glob(pb.removesuffix("/**").removesuffix("/*"), pa)
            for pb in norm_b
        ):
            matches += 1
    return matches / max(len(norm_a), len(norm_b))


def id_sort_key(item_id: str) -> tuple[str, int, str]:
    """Khóa sắp xếp ổn định theo domain và số thứ tự."""
    clean = item_id.removeprefix("CAND-")
    parts = clean.rsplit("-", 1)
    if len(parts) == 2 and parts[1].isdigit():
        return (parts[0], int(parts[1]), item_id)
    return (item_id, 0, item_id)


def utc_today_iso() -> str:
    """Ngày UTC hiện tại dạng YYYY-MM-DD."""
    return datetime.now(UTC).strftime("%Y-%m-%d")


@dataclass
class _SnapshotEntry:
    path: Path
    existed: bool
    content: bytes | None


class SafeMemoryTransaction:
    """Giao dịch cập nhật an toàn cho các file trong `docs/ai-memory/`.

    1. Kiểm tra mọi file đích đều thuộc `memory_dir`.
    2. Chụp bản sao lưu vào `docs/ai-memory/.backups/<timestamp>/`.
    3. Sau khi sửa xong, chạy `validator()` (nếu có); nếu lỗi hoặc văng ngoại lệ,
       tự động khôi phục nguyên trạng toàn bộ `target_files`.
    """

    def __init__(
        self,
        memory_dir: Path,
        target_files: Sequence[Path],
        validator: Callable[[], Any] | None = None,
    ) -> None:
        self.memory_dir = memory_dir.resolve()
        self.target_files = [p.resolve() for p in target_files]
        self.validator = validator
        self._snapshots: list[_SnapshotEntry] = []
        self.backup_dir: Path | None = None

    def __enter__(self) -> SafeMemoryTransaction:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        self.backup_dir = self.memory_dir / ".backups" / f"{stamp}-{os.getpid()}"
        self.backup_dir.mkdir(parents=True, exist_ok=True)

        for target in self.target_files:
            ensure_within_allowed(target, self.memory_dir)
            if target.is_file():
                raw = target.read_bytes()
                rel = target.relative_to(self.memory_dir)
                bkp = self.backup_dir / rel
                bkp.parent.mkdir(parents=True, exist_ok=True)
                bkp.write_bytes(raw)
                self._snapshots.append(_SnapshotEntry(path=target, existed=True, content=raw))
            else:
                self._snapshots.append(_SnapshotEntry(path=target, existed=False, content=None))
        return self

    def rollback(self) -> None:
        for snap in self._snapshots:
            if snap.existed and snap.content is not None:
                snap.path.parent.mkdir(parents=True, exist_ok=True)
                snap.path.write_bytes(snap.content)
            elif not snap.existed and snap.path.exists():
                if snap.path.is_file():
                    snap.path.unlink()
                elif snap.path.is_dir():
                    shutil.rmtree(snap.path)

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: Any,
    ) -> None:
        if exc_type is not None:
            self.rollback()
            return

        if self.validator is not None:
            result = self.validator()
            ok = getattr(result, "ok", bool(result))
            if not ok:
                errors = getattr(result, "errors", [str(result)])
                self.rollback()
                raise RuntimeError(
                    "SafeMemoryTransaction đã rollback do kiểm định thất bại:\n"
                    + "\n".join(f"- {e}" for e in errors)
                )
