"""Compatibility alias for official-document WPS profile loading."""

import sys

from docxtool.document.configuration import wps_profile

sys.modules[__name__] = wps_profile
