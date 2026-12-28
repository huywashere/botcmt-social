"""Protect local credentials with Windows DPAPI for the current Windows user."""

import base64
import ctypes
import os
from ctypes import wintypes


PREFIX = "dpapi:v1:"
SECRET_KEYS = frozenset({"gemini_api_key", "telegram_bot_token", "telegram_chat_id", "proxy_string"})


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _crypt(data, protect):
    if os.name != "nt":
        raise RuntimeError("Kho bí mật cần Windows DPAPI")
    source = ctypes.create_string_buffer(data)
    input_blob = _DataBlob(len(data), ctypes.cast(source, ctypes.POINTER(ctypes.c_ubyte)))
    output_blob = _DataBlob()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    function = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    function.argtypes = (
        [ctypes.POINTER(_DataBlob), wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p,
         ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob)]
        if protect else
        [ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
         ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob)]
    )
    function.restype = wintypes.BOOL
    args = (ctypes.byref(input_blob), "bot-cmt-fb", None, None, None, 0,
            ctypes.byref(output_blob)) if protect else (
            ctypes.byref(input_blob), None, None, None, None, 0,
            ctypes.byref(output_blob))
    if not function(*args):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(output_blob.pbData, output_blob.cbData)
    finally:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        kernel32.LocalFree(output_blob.pbData)


def protect(value):
    value = str(value or "")
    if not value:
        return value
    return PREFIX + base64.b64encode(_crypt(value.encode("utf-8"), True)).decode("ascii")


def reveal(value):
    value = str(value or "")
    if not value.startswith(PREFIX):
        return value
    return _crypt(base64.b64decode(value[len(PREFIX):], validate=True), False).decode("utf-8")
