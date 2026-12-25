"""Launch the WPS plugin from the source root: python src/wps.py verify|start."""

from apps.wps.main import main


if __name__ == "__main__":
    raise SystemExit(main())
