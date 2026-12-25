"""Compatibility entry point for running the Docxtool web service."""

from pathlib import Path
import sys


ENTRY_DIR = Path(__file__).resolve().parent
# Local checkout: src/server.py. Production mirror: repository-root server.py.
SRC = ENTRY_DIR if (ENTRY_DIR / "docxtool").is_dir() else ENTRY_DIR / "src"
ROOT = SRC.parent if SRC == ENTRY_DIR else ENTRY_DIR
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from docxtool.env import load_dotenv_file  # noqa: E402

load_dotenv_file(SRC / ".env")
# Installed/production deployments may keep the environment beside pyproject.
load_dotenv_file(ROOT / ".env")

from docxtool.web.app import main  # noqa: E402


if __name__ == "__main__":
    main()
