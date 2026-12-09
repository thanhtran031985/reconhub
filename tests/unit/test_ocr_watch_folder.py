"""Unit tests cho app/engine/ocr_watch_folder.py (Task 130 Bước 2)."""

from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.engine.ocr_watch_folder import (
    WatchFolderError,
    move_file_to_archive,
    resolve_confined_watch_dir,
    scan_ready_files,
)


def test_resolve_confined_watch_dir_valid_and_creates(tmp_path: Path) -> None:
    root = tmp_path / "ocr_inbox"
    sub = resolve_confined_watch_dir(root, "invoices/hcm", create_if_missing=True)
    assert sub.exists()
    assert sub.is_dir()
    assert sub.is_relative_to(root.resolve())
    assert sub.name == "hcm"


@pytest.mark.parametrize(
    "bad_subpath",
    [
        "../outside",
        "invoices/../../etc",
        "/abs/unix/path",
        "\\abs\\win\\path",
        "C:/Windows/System32",
        "processed",
        "invoices/failed",
        "bad\x00path",
    ],
)
def test_resolve_confined_watch_dir_blocks_traversal_and_reserved(tmp_path: Path, bad_subpath: str) -> None:
    root = tmp_path / "ocr_inbox"
    root.mkdir()
    with pytest.raises(WatchFolderError):
        resolve_confined_watch_dir(root, bad_subpath)


def test_resolve_confined_watch_dir_blocks_symlink_escape(tmp_path: Path) -> None:
    root = tmp_path / "ocr_inbox"
    root.mkdir()
    outside = tmp_path / "outside_secret"
    outside.mkdir()
    link_path = root / "evil_link"
    try:
        link_path.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Môi trường Windows không cấp quyền tạo symlink")

    with pytest.raises(WatchFolderError):
        resolve_confined_watch_dir(root, "evil_link")


def test_scan_ready_files_filters_temp_stability_ext_and_archive(tmp_path: Path) -> None:
    watch_dir = tmp_path / "inbox"
    watch_dir.mkdir()
    (watch_dir / "processed").mkdir()
    (watch_dir / "failed").mkdir()

    now_ts = time.time()
    old_ts = now_ts - 15.0

    # File hợp lệ & ổn định
    f_xml = watch_dir / "inv_01.xml"
    f_xml.write_text("<HDon/>", encoding="utf-8")
    os.utime(f_xml, (old_ts, old_ts))

    f_pdf = watch_dir / "inv_02.PDF"
    f_pdf.write_bytes(b"%PDF-1.4 sample")
    os.utime(f_pdf, (old_ts + 1.0, old_ts + 1.0))

    # File đang ghi dở (mtime quá mới)
    f_fresh = watch_dir / "inv_copying.pdf"
    f_fresh.write_bytes(b"%PDF-1.4 fresh")
    os.utime(f_fresh, (now_ts, now_ts))

    # File tạm, file ẩn, file sai đuôi, file rỗng, file trong processed/
    for ignored_name, data in [
        ("~$lock.xlsx", b"abc"),
        (".hidden.pdf", b"abc"),
        ("upload.part", b"abc"),
        ("temp.tmp", b"abc"),
        ("script.exe", b"MZ"),
        ("empty.xml", b""),
    ]:
        p = watch_dir / ignored_name
        p.write_bytes(data)
        os.utime(p, (old_ts, old_ts))

    archived = watch_dir / "processed" / "old.xml"
    archived.write_text("<HDon/>", encoding="utf-8")
    os.utime(archived, (old_ts, old_ts))

    ready = scan_ready_files(watch_dir, stability_sec=2.0, now_ts=now_ts)
    assert [p.name for p in ready] == ["inv_01.xml", "inv_02.PDF"]

    # Lọc riêng đuôi .xml
    only_xml = scan_ready_files(watch_dir, allowed_exts=[".xml"], stability_sec=2.0, now_ts=now_ts)
    assert [p.name for p in only_xml] == ["inv_01.xml"]


def test_move_file_to_archive_handles_collision_and_never_deletes(tmp_path: Path) -> None:
    watch_dir = tmp_path / "inbox"
    watch_dir.mkdir()
    dt = datetime(2026, 12, 9, 10, 30, 0, tzinfo=timezone.utc)

    f1 = watch_dir / "hd001.xml"
    f1.write_text("<HDon>1</HDon>", encoding="utf-8")
    dest1 = move_file_to_archive(f1, watch_dir, "processed", now_utc=dt)
    assert dest1.exists()
    assert not f1.exists()
    assert dest1.parent == watch_dir.resolve() / "processed" / "2026-12-09"
    assert dest1.read_text(encoding="utf-8") == "<HDon>1</HDon>"

    # File trùng tên lần 2 phải tự sinh hậu tố timestamp, không ghi đè file 1
    f2 = watch_dir / "hd001.xml"
    f2.write_text("<HDon>2</HDon>", encoding="utf-8")
    dest2 = move_file_to_archive(f2, watch_dir, "processed", now_utc=dt)
    assert dest2.exists()
    assert dest2 != dest1
    assert dest1.read_text(encoding="utf-8") == "<HDon>1</HDon>"
    assert dest2.read_text(encoding="utf-8") == "<HDon>2</HDon>"

    # Outcome failed
    f3 = watch_dir / "bad.pdf"
    f3.write_bytes(b"corrupt")
    dest3 = move_file_to_archive(f3, watch_dir, "failed", now_utc=dt)
    assert dest3.parent == watch_dir.resolve() / "failed" / "2026-12-09"
    assert dest3.exists()


def test_ocr_webhook_events_registered_and_mapper_compatible() -> None:
    from app.engine.webhook_events import (
        DOMAIN_EVENT_TYPES,
        get_event_variable_hints,
        is_valid_emitted_event_type,
        validate_webhook_event_pattern,
    )
    from app.engine.webhook_payload import build_sample_preview_envelope, transform_outbound_payload
    from app.engine.webhook_payload_mapper import extract_source_field_tree, get_mapper_presets

    for ev in ("OCR_DOC_APPROVED", "OCR_DOC_READY"):
        assert ev in DOMAIN_EVENT_TYPES
        assert validate_webhook_event_pattern(ev) == ev
        assert is_valid_emitted_event_type(ev)

        hints = get_event_variable_hints(ev)
        assert "{{data.header}}" in hints
        assert "{{data.lines}}" in hints
        assert "{{data.download_url}}" in hints
        assert "{{data.external_ref_id}}" in hints

        env = build_sample_preview_envelope(ev)
        assert env["event_type"] == ev
        assert env["data"]["header"]["doc_no"] == "00001234"
        assert len(env["data"]["lines"]) == 2
        assert env["data"]["download_url"].startswith(("http://", "https://"))

        # Slack & Teams transform
        slack = transform_outbound_payload(env, payload_mode="SLACK_CHAT")
        assert "00001234" in slack["text"] or "HD_00001234_ABC.xml" in slack["text"]
        teams = transform_outbound_payload(env, payload_mode="TEAMS_CARD")
        assert teams["@type"] == "MessageCard"

        # Visual JSON Payload Mapper source tree & presets
        tree = extract_source_field_tree(env)
        paths: list[str] = []

        def _collect(nodes: list[dict[str, object]], out: list[str]) -> None:
            for n in nodes:
                out.append(str(n.get("path", "")))
                children = n.get("children")
                if isinstance(children, list):
                    _collect(children, out)

        _collect(tree, paths)
        assert "data.header.doc_no" in paths
        assert "data.lines" in paths
        assert "data.download_url" in paths
        assert "data.external_ref_id" in paths

        presets = get_mapper_presets(ev)
        assert len(presets) >= 3

