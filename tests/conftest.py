"""Initialize the documented repository-local pytest scratch directory."""
from pathlib import Path


def pytest_configure(config):
    basetemp = config.getoption("basetemp")
    if not basetemp:
        return
    allowed = (config.rootpath / "local_recycle" / "test-runs" / "pytest").resolve()
    parent = Path(basetemp).resolve().parent
    # Create only this repository's ignored test-output directory. External
    # custom basetemp paths retain pytest's ordinary behavior.
    if parent == allowed or allowed in parent.parents:
        parent.mkdir(parents=True, exist_ok=True)
