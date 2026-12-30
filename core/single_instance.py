"""Keep one desktop window and restore it when launched again."""

import ctypes
import sys


def run_single_instance(title, run):
    if sys.platform != "win32":
        return run()

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_bool
    mutex = kernel32.CreateMutexW(None, False, "Local\\Flexphim.SocialCommentBot")
    already_running = bool(mutex) and ctypes.get_last_error() == 183
    try:
        if already_running:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
            user32.FindWindowW.restype = ctypes.c_void_p
            user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
            user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
            window = user32.FindWindowW(None, title)
            if window:
                user32.ShowWindow(window, 9)
                user32.SetForegroundWindow(window)
            return False
        run()
        return True
    finally:
        if mutex:
            kernel32.CloseHandle(mutex)
