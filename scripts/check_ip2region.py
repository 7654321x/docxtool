"""Local offline ip2region readiness check (public documentation sample IPs only).

Usage: .venv\\Scripts\\python.exe scripts/check_ip2region.py
Does not access the network or query any recorded user IP addresses.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
# Windows legacy code pages may garble Chinese place names in redirected logs.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main() -> int:
    from docxtool.wps_server.ip_location import _xdb_path, ip_location_label

    try:
        import ip2region.util as util
        import ip2region.searcher as searcher
    except ImportError:
        print("FAIL: py-ip2region is not installed in this Python environment.")
        return 1

    samples = (
        (4, util.IPv4, "113.118.113.77"),
        (6, util.IPv6, "240e:3b7:3272:d8d0:db09:c067:8d59:539e"),
    )
    failures = 0
    available = 0
    for version, version_tag, sample in samples:
        path = Path(_xdb_path(version))
        if not path.is_file():
            print("IPv{} NOT_CONFIGURED: {}".format(version, path))
            continue
        try:
            util.verify_from_file(str(path))
            reader = searcher.new_with_file_only(version_tag, str(path))
            try:
                raw = reader.search(sample)
            finally:
                reader.close()
            if not raw:
                raise ValueError("upstream public sample IP not found")
            display, source = ip_location_label(sample, "", "", "")
            if source != "离线 IP 库估算" or not display.startswith("中国"):
                raise ValueError("IP display did not use the offline database")
            print(
                "IPv{} PASS: {} bytes; SHA256={}; sample location={}".format(
                    version, path.stat().st_size, _sha256(path), display
                )
            )
            available += 1
        except Exception as exc:
            print("IPv{} FAIL: {} ({})".format(version, type(exc).__name__, str(exc)))
            failures += 1
    if available == 0 or failures:
        return 1
    print("IP2REGION_LOCAL_CHECK_PASS: {} database(s) verified".format(available))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
