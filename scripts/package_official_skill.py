"""Export the rules-only skill; never copy source, runtimes or private inputs.

Usage: python scripts/package_official_skill.py --output <new-directory>
"""
import argparse
import json
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]
DISTRIBUTION_VERSION = "rules-v1.0.0"
DISTRIBUTION_FILES = (
    "SKILL.md", "README.md", "agents/openai.yaml",
    "references/official-format.md", "references/recognition-and-preservation.md",
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output.resolve()
    archive = output.parent / ("docxtool-skill-" + DISTRIBUTION_VERSION + ".zip")
    if output.exists() or archive.exists():
        parser.error("Output directory and archive must both be new")
    template = ROOT / "skills/docxtool-skill"
    # Read all reviewed inputs before creating output; stale runtimes are excluded.
    sources = [(relative, (template / relative).read_bytes()) for relative in DISTRIBUTION_FILES]
    output.mkdir(parents=True)
    for relative, contents in sources:
        destination = output / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(contents)
    with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED) as bundle:
        for relative in DISTRIBUTION_FILES:
            bundle.write(output / relative, "docxtool-skill/" + relative)
    print(json.dumps({"output": str(output), "archive": str(archive),
                      "files": len(sources), "version": DISTRIBUTION_VERSION}, ensure_ascii=False))


if __name__ == "__main__":
    main()
