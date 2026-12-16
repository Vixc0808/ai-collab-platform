"""Local-only encrypted storage for API credentials (Windows DPAPI)."""

from __future__ import annotations

import ctypes
import json
import os
from ctypes import wintypes
from typing import Any

from .config import get_storage_paths


SECRETS_FILENAME = "secrets.dpapi"


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _require_windows() -> None:
    if os.name != "nt":
        raise RuntimeError("Windows DPAPI is required for local credential storage")


def _blob_from_bytes(data: bytes) -> tuple[_DataBlob, ctypes.Array]:
    buffer = ctypes.create_string_buffer(data, len(data))
    blob = _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    return blob, buffer


def protect(data: bytes) -> bytes:
    _require_windows()
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    in_blob, _keepalive = _blob_from_bytes(data)
    out_blob = _DataBlob()
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob), None, None, None, None, 0x01, ctypes.byref(out_blob)
    )
    if not ok:
        raise OSError(ctypes.get_last_error(), "CryptProtectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))


def unprotect(data: bytes) -> bytes:
    _require_windows()
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    in_blob, _keepalive = _blob_from_bytes(data)
    out_blob = _DataBlob()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, None, None, None, 0x01, ctypes.byref(out_blob)
    )
    if not ok:
        raise OSError(ctypes.get_last_error(), "CryptUnprotectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))


def secrets_file_path():
    return get_storage_paths().data_dir / SECRETS_FILENAME


def load_secrets() -> dict[str, Any]:
    path = secrets_file_path()
    if not path.exists():
        return {}
    try:
        payload = unprotect(path.read_bytes()).decode("utf-8")
        data = json.loads(payload)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_secrets(data: dict[str, Any]) -> None:
    path = secrets_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    encrypted = protect(json.dumps(data, ensure_ascii=False).encode("utf-8"))
    temp = path.with_suffix(".tmp")
    temp.write_bytes(encrypted)
    os.replace(temp, path)


PROVIDER_DEFAULTS: dict[str, dict[str, str]] = {
    "deepseek": {
        "base_url": "https://api.deepseek.com",
        "chat_model": "",
        "reasoner_model": "",
    },
    "doubao": {
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "chat_model": "",
        "image_model": "",
        "video_model": "",
        "quota_mode": "free_only",
    },
}


def get_public_settings() -> dict[str, Any]:
    store = load_secrets()
    result: dict[str, Any] = {}
    for provider, defaults in PROVIDER_DEFAULTS.items():
        stored = store.get(provider, {}) if isinstance(store.get(provider), dict) else {}
        item: dict[str, Any] = {key: stored.get(key, default) for key, default in defaults.items()}
        item["configured"] = bool(str(stored.get("api_key", "")).strip())
        result[provider] = item
    return result


def update_settings(updates: dict[str, Any]) -> dict[str, Any]:
    store = load_secrets()
    for provider, defaults in PROVIDER_DEFAULTS.items():
        patch = updates.get(provider)
        if not isinstance(patch, dict):
            continue
        target = store.setdefault(provider, {})
        for field in defaults:
            if field in patch:
                target[field] = str(patch.get(field) or "").strip()
        if provider == "doubao":
            mode = str(target.get("quota_mode") or "free_only").strip()
            target["quota_mode"] = mode if mode in {"free_only", "paid_allowed"} else "free_only"
        api_key = str(patch.get("api_key") or "").strip()
        if api_key:
            target["api_key"] = api_key
    save_secrets(store)
    return get_public_settings()
