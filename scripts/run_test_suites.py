"""Selective test suites. All original tests remain available in the full suite."""

from pathlib import Path
import argparse

ROOT = Path(__file__).resolve().parents[1]
DOMAIN_NAMES = ("document", "web", "wps", "paper", "reader", "infra")
FAST_FILES = (
    "tests/test_test0_corpus_smoke.py",
    "tests/test_test_suite_runner.py",
    "tests/test_test2_fixture_pairs.py",
    "tests/test_document_models.py",
    "tests/test_document_pipeline_integration.py",
    "tests/test_engine_render_options.py",
    "tests/test_recognition_beam_path_rank.py",
    "tests/test_web_routing.py",
    "tests/test_web_task_state.py",
    "tests/test_wps_server_auth.py",
    "tests/paper/test_paper_authority.py",
    "tests/reader/test_reader_paths.py",
)


def module_paths():
    return tuple(
        sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "tests").rglob("test_*.py"))
    )


def domain(path):
    p = Path(path)
    parts = p.parts
    name = p.name
    if "wps" in parts or name.startswith(("test_wps_", "test_wps_server_")):
        return "wps"
    if "paper" in parts or name.startswith("test_paper_"):
        return "paper"
    if "reader" in parts or name.startswith("test_reader_"):
        return "reader"
    if name.startswith(
        (
            "test_web_",
            "test_admin_",
            "test_server_",
            "test_public_gateway",
            "test_user_auth",
            "test_upload_admission",
            "test_database_storage",
            "test_diagnostics_logging",
        )
    ):
        return "web"
    if name.startswith(
        (
            "test_architecture",
            "test_module_",
            "test_deployment",
            "test_packaging",
            "test_frontend_",
            "test_pages_",
            "test_public_metadata",
            "test_build_",
            "test_entrypoint",
            "test_env_loader",
            "test_cross_end_contract",
            "test_version_consistency",
            "test_resources",
            "test_test_suite_runner",
        )
    ):
        return "infra"
    return "document"


def selection(suite, domains=()):
    modules = module_paths()
    if suite == "fast":
        missing = set(FAST_FILES) - set(modules)
        if missing:
            raise ValueError("Missing fast suite modules: " + ", ".join(sorted(missing)))
        return FAST_FILES
    if suite == "full":
        return ("tests/test_test0_corpus_smoke.py",) + tuple(
            x for x in modules if x != "tests/test_test0_corpus_smoke.py"
        )
    if suite == "regression":
        if not domains:
            raise ValueError("Regression requires --domain NAME")
        included = set(DOMAIN_NAMES) if "all" in domains else set(domains)
        selected = tuple(x for x in modules if domain(x) in included)
        if included.intersection(("document", "paper", "wps")):
            first = "tests/test_test0_corpus_smoke.py"
            return (first,) + tuple(x for x in selected if x != first)
        return selected
    raise ValueError("Unrecognized suite")


def main(argv=None):
    import pytest

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("fast", "regression", "full"), default="fast")
    parser.add_argument("--domain", choices=DOMAIN_NAMES + ("all",), action="append", default=[])
    parser.add_argument(
        "--list", action="store_true", help="Display selected modules without executing"
    )
    parser.add_argument(
        "--include-deployment", action="store_true", help="Run deployment-marked tests too"
    )
    parser.add_argument("--durations", type=int, default=10)
    args, additional = parser.parse_known_args(argv)
    if args.suite != "regression" and args.domain:
        parser.error("--domain requires --suite regression")
    try:
        selected = selection(args.suite, args.domain)
    except ValueError as exc:
        parser.error(str(exc))
    print(
        "SUITE",
        args.suite,
        "MODULES",
        len(selected),
        "OMITTED",
        len(set(module_paths()) - set(selected)),
    )
    print("DEPLOYMENT", ("included" if args.include_deployment else "excluded"))
    if args.list:
        for p in selected:
            print(p, domain(p))
        return 0
    if (
        args.suite in ("fast", "regression")
        and selected
        and selected[0] == "tests/test_test0_corpus_smoke.py"
    ):
        if not (ROOT / "test_docx" / "test0" / "样本映射.json").is_file():
            parser.error(
                "test0 corpus is required for the selected suite, but its manifest is missing"
            )
    temp = "local_recycle/test-runs/pytest/suite-" + args.suite
    (ROOT / temp).parent.mkdir(parents=True, exist_ok=True)
    opts = [
        "-q",
        "-o",
        "addopts=",
        "-o",
        "cache_dir=local_recycle/test-runs/pytest/cache",
        "--basetemp=" + temp,
        "--durations=" + str(args.durations),
    ]
    if not args.include_deployment:
        opts.extend(["-m", "not deployment"])
    return pytest.main(opts + list(selected) + additional)


if __name__ == "__main__":
    raise SystemExit(main())
