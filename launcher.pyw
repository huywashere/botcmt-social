"""Start the desktop app without a console and record startup failures."""

import ctypes
import os
import sys
import traceback
from pathlib import Path


ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

try:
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
