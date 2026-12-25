"""Validate the host-owned WPS format-settings UI assets.

Web and WPS intentionally maintain separate presentation layers.  This script
is kept as a compatibility entry point for existing validation commands; it no
longer copies Web HTML/CSS/renderers into the WPS package.
"""

from __future__ import annotations

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WPS_ROOT = ROOT / "src" / "apps" / "wps"

# Backward-compatible export for older imports.  Shared UI assets are no longer
# copied from resources/frontend into apps/wps.
ASSETS = ()

WPS_UI_ASSETS = (
    "official-format-settings-ui.html",
    "official-format-settings-ui.css",
    "official-format-settings-ui.js",
    "official-format-settings-adapter.js",
    "paper/paper-format-settings-ui.html",
    "paper/paper-format-settings-ui.css",
    "paper/paper-format-settings-ui.js",
    "paper/paper-format-settings-adapter.js",
)

HOST_PAGES = (
    "format-settings.html",
    "paper/paper-format-settings.html",
)

PACKAGING_MANIFESTS = (
    "DocxToolWps.spec",
    "main.py",
)

LEGACY_SHARED_REFERENCES = (
    "shared/official-format-settings",
    "shared/paper-format-settings",
    "../shared/official-format-settings",
    "../shared/paper-format-settings",
)


def validate_wps_ui_ownership() -> None:
    missing = [name for name in WPS_UI_ASSETS if not (WPS_ROOT / name).is_file()]
    if missing:
        raise SystemExit("missing WPS-owned format-settings asset: " + ", ".join(missing))

    for relative in (*HOST_PAGES, *PACKAGING_MANIFESTS):
        source = (WPS_ROOT / relative).read_text(encoding="utf-8")
        for legacy in LEGACY_SHARED_REFERENCES:
            if legacy in source:
                raise SystemExit(f"WPS runtime still references legacy shared UI: {relative}: {legacy}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--check",
        action="store_true",
        help="validate that WPS format-settings pages use WPS-owned UI assets",
    )
    parser.parse_args()
    validate_wps_ui_ownership()


if __name__ == "__main__":
    main()
