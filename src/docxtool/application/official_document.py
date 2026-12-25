"""Compatibility alias. The public API now lives in docxtool.document.official_service."""

import sys

from docxtool.document import official_service

# Keep one module object: old imports, exception classes and patched dependencies
# must all refer to the implementation, not a detached copy of its globals.
sys.modules[__name__] = official_service
