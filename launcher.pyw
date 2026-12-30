"""Start the desktop app without a console and record startup failures."""

import ctypes
import os
import sys
import traceback
from pathlib import Path


ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
kernel32.CreateMutexW.restype = ctypes.c_void_p
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
kernel32.CloseHandle.restype = ctypes.c_bool
user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
user32.FindWindowW.restype = ctypes.c_void_p
user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
mutex = kernel32.CreateMutexW(None, False, "Local\\Flexphim.SocialCommentBot")
already_running = bool(mutex) and ctypes.get_last_error() == 183

try:
    if already_running:
        window = user32.FindWindowW(None, "Social Comment Bot")
        if window:
            user32.ShowWindow(window, 9)
            user32.SetForegroundWindow(window)
    else:
        from main import main
        main()
except Exception:
    log_path = ROOT / "bot_startup_error.log"
    log_path.write_text(traceback.format_exc(), encoding="utf-8")
    ctypes.windll.user32.MessageBoxW(
        None,
        f"Không mở được bot. Xem lỗi tại:\n{log_path}",
        "Lỗi khởi động bot",
        0x10,
    )
finally:
    if mutex:
        kernel32.CloseHandle(mutex)
