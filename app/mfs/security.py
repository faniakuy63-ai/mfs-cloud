"""凭据加密：Windows DPAPI。用于墨西哥网络配置里的代理密码。

数据库只存密文，界面只显示"已设置"。
"""

from __future__ import annotations

import base64
import ctypes
import sys
from ctypes import wintypes

_ENTROPY = b"MexicoFaithStudioFree.v1"
_UI_FORBIDDEN = 0x1


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes):
    buffer = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), buffer


def _crypt(data: bytes, protect: bool) -> bytes:
    if sys.platform != "win32":
        raise RuntimeError("凭据加密依赖 Windows DPAPI")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_Blob), wintypes.LPCWSTR, ctypes.POINTER(_Blob),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_Blob), ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(_Blob),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL

    blob_in, _k1 = _blob(data)
    blob_entropy, _k2 = _blob(_ENTROPY)
    blob_out = _Blob()

    if protect:
        ok = crypt32.CryptProtectData(
            ctypes.byref(blob_in), "MexicoFaithStudioFree",
            ctypes.byref(blob_entropy), None, None, _UI_FORBIDDEN, ctypes.byref(blob_out),
        )
    else:
        desc = wintypes.LPWSTR()
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), ctypes.byref(desc),
            ctypes.byref(blob_entropy), None, None, _UI_FORBIDDEN, ctypes.byref(blob_out),
        )
    if not ok:
        raise OSError(ctypes.get_last_error(), "DPAPI 调用失败")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def encrypt(plaintext: str) -> str:
    return base64.b64encode(_crypt(plaintext.encode("utf-8"), True)).decode("ascii")


def decrypt(ciphertext: str) -> str:
    return _crypt(base64.b64decode(ciphertext.encode("ascii")), False).decode("utf-8")


def mask(value: str, keep: int = 2) -> str:
    if not value:
        return ""
    return "•" * min(len(value), 8) + value[-keep:] if len(value) > keep else "•" * len(value)
