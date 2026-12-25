"""Produce a verified snapshot of the allowed Linux source files.

Output is in an isolated caller-provided directory; no secrets, runtime DBs,
other working-tree files, or server deployment mirror are included.
"""
import argparse
import hashlib
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from package_wps_linux_transfer import archive_bytes, current_version  # noqa: E402


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--output-dir", type=Path, required=True)
    args = p.parse_args()
    version = current_version()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    dest = args.output_dir / ("docxtool-linux-source-" + version + ".tar.gz")
    content, manifest = archive_bytes(version)
    with dest.open("xb") as f:
        f.write(content)
    print("LINUX_SOURCE_SNAPSHOT", dest, "files", len(manifest["sha256"]),
          "sha256", hashlib.sha256(content).hexdigest())


if __name__ == "__main__":
    main()
