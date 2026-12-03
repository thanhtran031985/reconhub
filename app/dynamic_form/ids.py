"""Hàm tạo component ID chuẩn cho Dynamic Form (Task 115)."""

from __future__ import annotations


def df_input_id(form_key: str, field_code: str) -> dict[str, str]:
    return {"type": "df-input", "form": form_key, "field": field_code}


def df_bool_id(form_key: str, field_code: str) -> dict[str, str]:
    return {"type": "df-bool", "form": form_key, "field": field_code}


def df_wrap_id(form_key: str, field_code: str) -> dict[str, str]:
    return {"type": "df-wrap", "form": form_key, "field": field_code}


def df_error_id(form_key: str, field_code: str) -> dict[str, str]:
    return {"type": "df-error", "form": form_key, "field": field_code}


def df_meta_id(form_key: str) -> dict[str, str]:
    return {"type": "df-meta", "form": form_key}


def df_save_btn_id(form_key: str) -> dict[str, str]:
    return {"type": "df-save-btn", "form": form_key}


def df_saved_signal_id(form_key: str) -> dict[str, str]:
    return {"type": "df-saved-signal", "form": form_key}


def df_global_error_id(form_key: str) -> dict[str, str]:
    return {"type": "df-global-error", "form": form_key}


def df_modal_id(form_key: str) -> dict[str, str]:
    return {"type": "df-modal", "form": form_key}


def df_modal_content_id(form_key: str) -> dict[str, str]:
    return {"type": "df-modal-content", "form": form_key}
