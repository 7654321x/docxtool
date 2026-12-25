"""Initialize the documented repository-local pytest scratch directory."""
from pathlib import Path


def pytest_configure(config):
    basetemp = config.getoption("basetemp")
    if not basetemp:
        return
    allowed = (config.rootpath / "local_recycle" / "test-runs" / "pytest").resolve()
    base = Path(basetemp)
    # On Windows/Python 3.8, resolving a not-yet-existing relative path
    # can return a relative path; anchor it before doing containment checks.
    if not base.is_absolute():
        base = Path.cwd() / base
    parent = base.parent.resolve()
    # Create only this repository's ignored test-output directory. External
    # custom basetemp paths retain pytest's ordinary behavior.
    if parent == allowed or allowed in parent.parents:
        parent.mkdir(parents=True, exist_ok=True)
