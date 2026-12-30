"""Stable writable data and bundled read-only UI locations."""

import sys
from pathlib import Path


SOURCE_ROOT = Path(__file__).resolve().parent.parent
DATA_ROOT = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else SOURCE_ROOT
RESOURCE_ROOT = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else SOURCE_ROOT
