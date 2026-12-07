from __future__ import annotations

import ctypes
import os
from typing import Optional


ERROR_ALREADY_EXISTS = 183
MUTEX_NAME = "Local\\UnipusAI-Helper-Desktop"


def acquire_single_instance(name: str = MUTEX_NAME) -> Optional[int]:
    if os.name != "nt":
        return 1
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    ctypes.set_last_error(0)
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        error = ctypes.get_last_error()
        raise OSError(error, "无法创建程序单实例互斥锁")
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(ctypes.c_void_p(handle))
        return None
    return int(handle)


def release_single_instance(handle: Optional[int]) -> None:
    if os.name == "nt" and handle:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
        kernel32.CloseHandle(ctypes.c_void_p(handle))
