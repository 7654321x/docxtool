"""Filesystem paths used by the Docxtool package."""

from __future__ import annotations

import os
from pathlib import Path

try:
    from importlib.resources import files as resource_files
except ImportError:  # Python 3.8
    from importlib_resources import files as resource_files


PACKAGE_ROOT = Path(__file__).resolve().parent


def _is_source_tree() -> bool:
    return PACKAGE_ROOT.parent.name == "src" and PACKAGE_ROOT.parents[1].joinpath("pyproject.toml").exists()


def _user_data_root() -> Path:
    override = os.environ.get("DOCXTOOL_HOME")
    if override:
        return Path(override)
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if base:
            return Path(base).joinpath("docxtool")
        return Path.home().joinpath("AppData", "Local", "docxtool")
    base = os.environ.get("XDG_STATE_HOME")
    if base:
        return Path(base).joinpath("docxtool")
    return Path.home().joinpath(".local", "state", "docxtool")


PROJECT_ROOT = PACKAGE_ROOT.parents[1] if _is_source_tree() else _user_data_root()


def project_path(*parts: str) -> Path:
    return PROJECT_ROOT.joinpath(*parts)


def resource_path(*parts: str) -> Path:
    # Public site sources now live with the rest of the product under src/.
    # Existing production package mirrors the site to resources/frontend/pages.
    if len(parts) >= 2 and parts[:2] == ("frontend", "pages"):
        source_site = project_path("src", "frontend", "site")
        if source_site.is_dir():
            return source_site.joinpath(*parts[2:])
    return project_path("resources", *parts)


def var_path(*parts: str) -> Path:
    return project_path("var", *parts)


def default_format_config_path() -> Path:
    override = os.environ.get("DOCXTOOL_CONFIG_PATH") or os.environ.get("FORMAT_CONFIG_PATH")
    if override:
        return Path(override)
    return Path(resource_files("docxtool.resources").joinpath("config/default-format.json"))


def runtime_dir(kind: str, env_name: str) -> Path:
    override = os.environ.get(env_name)
    if override:
        path = Path(override)
        return path if path.is_absolute() else project_path(str(path))
    return var_path(kind)
