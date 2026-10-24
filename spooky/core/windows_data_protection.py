"""
Encrypts small secrets for the current Windows user with DPAPI
(CryptProtectData), the way Windows apps keep tokens on disk. Only the same
Windows user on the same PC can decrypt them, so a copied file is useless
anywhere else.
"""

import ctypes
from ctypes import wintypes

# Never show a Windows prompt: this runs on background threads.
CRYPTPROTECT_UI_FORBIDDEN = 0x01


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# Declared explicitly so the pointers are 64-bit on 64-bit Python.
_crypt32.CryptProtectData.argtypes = [
    ctypes.POINTER(_DataBlob),
    wintypes.LPCWSTR,
    ctypes.POINTER(_DataBlob),
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(_DataBlob),
]
_crypt32.CryptProtectData.restype = wintypes.BOOL
_crypt32.CryptUnprotectData.argtypes = [
    ctypes.POINTER(_DataBlob),
    ctypes.POINTER(wintypes.LPWSTR),
    ctypes.POINTER(_DataBlob),
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(_DataBlob),
]
_crypt32.CryptUnprotectData.restype = wintypes.BOOL
_kernel32.LocalFree.argtypes = [ctypes.c_void_p]
_kernel32.LocalFree.restype = ctypes.c_void_p


def _transform(crypt_function, input_bytes: bytes) -> bytes:
    input_buffer = ctypes.create_string_buffer(input_bytes, len(input_bytes))
    input_blob = _DataBlob(len(input_bytes), ctypes.cast(input_buffer, ctypes.POINTER(ctypes.c_char)))
    output_blob = _DataBlob()
    if not crypt_function(
        ctypes.byref(input_blob), None, None, None, None, CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(output_blob)
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(output_blob.pbData, output_blob.cbData)
    finally:
        # DPAPI allocates the output; it has to be freed with LocalFree.
        _kernel32.LocalFree(ctypes.cast(output_blob.pbData, ctypes.c_void_p))


def protect_for_current_windows_user(plain_bytes: bytes) -> bytes:
    return _transform(_crypt32.CryptProtectData, plain_bytes)


def unprotect_for_current_windows_user(protected_bytes: bytes) -> bytes:
    """Raises OSError if the data was protected by another Windows user or PC."""
    return _transform(_crypt32.CryptUnprotectData, protected_bytes)
