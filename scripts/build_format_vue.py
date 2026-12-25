"""Build the Vue 3 island used by the public /format page."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


FORMAT_APP_ROOT = Path("src/frontend/format-app")
FORMAT_APP_OUTPUTS = (
    Path("src/frontend/site/assets/format-vue.js"),
    Path("src/frontend/site/assets/format-vue.css"),
)


def _npm_executable() -> str:
    npm = shutil.which("npm.cmd") or shutil.which("npm")
    if not npm:
        raise RuntimeError("npm is required to build src/frontend/format-app")
    return npm


def build_format_vue(*, repository_root: Path) -> tuple[Path, ...]:
    """Build the format Vue island and return its generated asset paths."""

    repository_root = repository_root.resolve()
    app_root = repository_root / FORMAT_APP_ROOT
    package_json = app_root / "package.json"
    package_lock = app_root / "package-lock.json"
    node_modules = app_root / "node_modules"

    if not package_json.is_file():
        raise FileNotFoundError(f"Vue format app package is missing: {package_json}")
    if not package_lock.is_file():
        raise FileNotFoundError(f"Vue format app lockfile is missing: {package_lock}")
    if not node_modules.is_dir():
        raise RuntimeError(
            "Vue format app dependencies are not installed. "
            "Run npm ci --prefix src/frontend/format-app before packaging."
        )

    completed = subprocess.run(
        [_npm_executable(), "run", "build"],
        cwd=app_root,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"Vue format app build failed with exit code {completed.returncode}"
        )

    outputs = tuple(repository_root / relative for relative in FORMAT_APP_OUTPUTS)
    missing = [path for path in outputs if not path.is_file()]
    if missing:
        joined = ", ".join(str(path) for path in missing)
        raise RuntimeError(f"Vue format app build did not create expected outputs: {joined}")
    return outputs


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    for output in build_format_vue(repository_root=root):
        print(output)
