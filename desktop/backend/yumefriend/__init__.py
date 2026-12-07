import os
from pathlib import Path

__version__ = "0.1.3"
DESKTOP_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("YUMEFRIEND_DATA_DIR", DESKTOP_ROOT.parent / "user_data"))
RESOURCES_DIR = Path(os.environ.get("YUMEFRIEND_RESOURCES_DIR", DESKTOP_ROOT))
