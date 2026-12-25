"""Per-user WPS runtime paths shared by Windows and Linux (never system-wide)."""

from __future__ import annotations

import os
from pathlib import Path
import sys


def wps_data_root() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        if not base:
            raise RuntimeError("WPS_LOCALAPPDATA_MISSING")
        return Path(base) / "DocxTool" / "wps"
    if sys.platform == "linux":
        xdg_state = os.environ.get("XDG_STATE_HOME", "")
        base = Path(xdg_state) if xdg_state and Path(xdg_state).is_absolute() else Path.home() / ".local" / "state"
        return base / "docxtool" / "wps"
    raise RuntimeError("WPS_PLATFORM_UNSUPPORTED")
