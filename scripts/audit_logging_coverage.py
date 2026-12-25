"""Read-only repository logging coverage inventory.

This tool reports exception handlers lacking an obvious *local* logging call.
Such a handler is not automatically a defect: pure validators and propagated
exceptions can be legitimately observed at a higher-level owner. The output
is an audit queue, never an automatic exception-instrumentation instruction.

Usage:
  python scripts/audit_logging_coverage.py
  python scripts/audit_logging_coverage.py --json
"""
from __future__ import annotations

import argparse
import ast
import json
import re
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
LOG_CALLS = frozenset({
    "log", "debug", "info", "warning", "warn", "error", "exception",
    "critical", "log_event", "log_failure_evidence", "log_failure_diagnostics",
    "_reader_event", "_reader_failure", "_storage_failure",
    "record_cleanup_failure", "_raise_recovery_error", "_log_shadow_failure",
    "show_startup_error", "_api_step", "_log_unexpected_worker_error",
    "_log_version_check_failure", "_log_transaction_hash_failure",
    "_log_record_decode_failure", "_report_log_output_failure",
})
DELEGATED_CALLS = frozenset({"handle_loop_error"})
BROWSER_LOG = re.compile(r"\bconsole\.(?:debug|info|log|warn|error)\s*\(")
JS_CATCH = re.compile(r"\bcatch\s*(?:\([^)]*\))?\s*\{")
JS_PROMISE_CATCH = re.compile(r"\.catch\s*\(")
JS_SOURCE_SUFFIXES = frozenset({".js", ".mjs", ".cjs", ".ts", ".tsx", ".vue", ".html"})
BUNDLED_JS_NAMES = frozenset({"format-vue.js"})
# These retired site copies are excluded by the canonical frontend builder.
RETIRED_JS_PATHS = frozenset({
    "frontend/site/assets/official-format-settings-wps-adapter.js",
    "frontend/site/assets/paper-format-settings-wps-adapter.js",
})


def domain(path: Path) -> str:
    parts = path.as_posix().lower()
    if "/apps/reader/" in "/" + parts:
        return "reader"
    if "/apps/paper/" in "/" + parts:
        return "paper"
    if "/apps/wps/" in "/" + parts:
        return "wps"
    if "/docxtool/web/" in "/" + parts or "/frontend/" in "/" + parts:
        return "web"
    if "/docxtool/wps_server/" in "/" + parts:
        return "wps_server"
    if "/docxtool/document/" in "/" + parts:
        return "document"
    if "/docxtool/sdk/" in "/" + parts:
        return "sdk"
    return "other"


def handler_status(handler: ast.ExceptHandler) -> str:
    calls = [
        node for statement in handler.body for node in ast.walk(statement)
        if isinstance(node, ast.Call)
    ]
    names = [
        (node.func.attr if isinstance(node.func, ast.Attribute) else node.func.id
         if isinstance(node.func, ast.Name) else "")
        for node in calls
    ]
    if any(name in LOG_CALLS for name in names):
        return "logged_locally"
    if any(name in DELEGATED_CALLS for name in names):
        return "delegated_to_owner"
    # A conditional or nested raise is not evidence that the handler always
    # propagates. Keep ambiguous branches in the owner-review queue.
    if isinstance(handler.body[-1], ast.Raise) and not any(
        isinstance(node, (ast.Return, ast.Break, ast.Continue))
        for statement in handler.body[:-1] for node in ast.walk(statement)
    ):
        return "propagated_without_local_log"
    return "handled_without_local_log"


def audit(root: Path = ROOT / "src") -> dict:
    by_domain: Dict[str, Counter] = {}
    examples: Dict[str, List[dict]] = {}
    delegated_examples: Dict[str, List[dict]] = {}
    scan_errors: List[dict] = []
    files = 0
    for path in sorted(root.rglob("*.py")):
        if any(part in {"__pycache__", "build", "dist", "node_modules"} for part in path.parts):
            continue
        try:
            source = path.read_text(encoding="utf-8-sig")
            tree = ast.parse(source, filename=str(path))
        except (OSError, UnicodeError, SyntaxError) as exc:
            scan_errors.append({"file": path.relative_to(root).as_posix(),
                                "error_type": type(exc).__name__})
            continue
        files += 1
        key = domain(path)
        summary = by_domain.setdefault(key, Counter())
        summary["python_files"] += 1
        for handler in (node for node in ast.walk(tree) if isinstance(node, ast.ExceptHandler)):
            status = handler_status(handler)
            summary["exception_handlers"] += 1
            summary[status] += 1
            row = {
                "file": path.relative_to(root).as_posix(),
                "line": handler.lineno,
                "status": status,
                "anchor": " ".join(ast.get_source_segment(source, handler).split()),
            }
            if status == "delegated_to_owner":
                delegated_examples.setdefault(key, []).append(row)
            elif status != "logged_locally":
                examples.setdefault(key, []).append(row)
    js_calls = Counter()
    js_errors: Dict[str, Counter] = {}
    js_error_examples: Dict[str, List[dict]] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in JS_SOURCE_SUFFIXES:
            continue
        if path.relative_to(root).as_posix() in RETIRED_JS_PATHS or path.name in BUNDLED_JS_NAMES or any(
            part in {"node_modules", "dist", "build", "__pycache__"} for part in path.parts
        ):
            continue
        try:
            source = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as exc:
            scan_errors.append({"file": path.relative_to(root).as_posix(),
                                "error_type": type(exc).__name__})
            continue
        key = domain(path)
        js_calls[key] += len(BROWSER_LOG.findall(source))
        catches = list(JS_CATCH.finditer(source))
        promises = list(JS_PROMISE_CATCH.finditer(source))
        if catches or promises:
            summary = js_errors.setdefault(key, Counter())
            summary["catch_blocks"] += len(catches)
            summary["promise_catch_calls"] += len(promises)
            rows = js_error_examples.setdefault(key, [])
            for kind, matches in (("catch", catches), ("promise_catch", promises)):
                for match in matches:
                    # A lexical anchor, not a JavaScript AST or proof of coverage.
                    start = source.rfind("\n", 0, match.start()) + 1
                    end = source.find("\n", match.end())
                    if end == -1:
                        end = len(source)
                    else:
                        following = source.find("\n", end + 1)
                        end = len(source) if following == -1 else following
                    rows.append({
                        "file": path.relative_to(root).as_posix(),
                        "line": source.count("\n", 0, match.start()) + 1,
                        "kind": kind,
                        "anchor": " ".join(source[start:end].split()),
                    })
    result = {
        "scope": "source Python exception handlers plus JS/TS/Vue/HTML console, catch and Promise.catch sites",
        "meaning": "unlogged sites require owner-by-owner review, not automatic ERROR injection; JS error sites are inventory candidates, not automatic defects",
        "python_files_scanned": files,
        "scan_errors": scan_errors,
        "domains": {k: dict(by_domain[k]) for k in sorted(by_domain)},
        "unlogged_candidates": {k: examples[k] for k in sorted(examples)},
        "delegated_candidates": {k: delegated_examples[k] for k in sorted(delegated_examples)},
        "javascript_console_sites": dict(js_calls),
        "javascript_error_sites": {k: dict(js_errors[k]) for k in sorted(js_errors)},
        "javascript_error_candidates": {k: js_error_examples[k] for k in sorted(js_error_examples)},
    }
    return result


def candidate_inventory(report: dict) -> List[list]:
    """Stable lexical keys; preserve multiplicity and ignore shifting line numbers."""
    return sorted(
        [row["file"], row.get("status", row.get("kind")), row["anchor"]]
        for section in ("unlogged_candidates", "javascript_error_candidates")
        for rows in report[section].values() for row in rows
    )


def new_candidates(report: dict, baseline: dict) -> List[list]:
    """Existing pending debt is not a review approval; reject new candidates."""
    known = Counter(tuple(row) for row in baseline["pending"])
    for entry in baseline["reviewed"]:
        if not entry["reason"].strip():
            raise ValueError("Reviewed logging candidate requires a reason")
        known[tuple(entry["candidate"])] += 1
    current = Counter(tuple(row) for row in candidate_inventory(report))
    return [list(row) for row in sorted((current - known).elements())]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Emit machine-readable audit")
    parser.add_argument("--root", type=Path, default=ROOT / "src")
    parser.add_argument("--baseline", type=Path, help="Report candidates not in the pending/reviewed inventory")
    args = parser.parse_args(argv)
    report = audit(args.root)
    if args.baseline is not None:
        baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
        report["new_candidates"] = new_candidates(report, baseline)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("一键排版工具 logging coverage inventory (advisory, read-only)")
        for name, summary in report["domains"].items():
            print(
                "%-12s files=%4d handlers=%4d local=%4d propagated=%4d handled=%4d"
                % (name, summary["python_files"], summary.get("exception_handlers", 0),
                   summary.get("logged_locally", 0),
                   summary.get("propagated_without_local_log", 0),
                   summary.get("handled_without_local_log", 0))
            )
        print("JavaScript console sites:", report["javascript_console_sites"])
        print("JavaScript catch / Promise.catch sites:", report["javascript_error_sites"])
        print("All uncovered candidate locations: --json")
        for error in report["scan_errors"]:
            print("Source scan failed: {file} ({error_type})".format(**error))
        if args.baseline is not None:
            print("New candidates requiring review:", len(report["new_candidates"]))
    return 1 if report["scan_errors"] or report.get("new_candidates") else 0


if __name__ == "__main__":
    raise SystemExit(main())
