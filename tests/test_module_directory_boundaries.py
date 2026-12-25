"""Regression gates for canonical capability directories and legacy facades."""

from __future__ import annotations

import ast
from pathlib import Path
import pickle

from docxtool.sdk import models
from docxtool.sdk.contracts import bindings, host, meta, primitives, recognition


ROOT = Path(__file__).resolve().parents[1]


def test_sdk_contract_classes_reexport_exact_owner_objects_and_pickle():
    assert models.RecognitionPlan is recognition.RecognitionPlan
    assert models.RecognitionBlock is recognition.RecognitionBlock
    assert models.HostSnapshot is host.HostSnapshot
    assert models.HostStorySummary is meta.HostStorySummary
    assert models.RecognitionBinding is bindings.RecognitionBinding
    assert models.stable_id is primitives.stable_id
    sample = models.HostStorySummary(
        story_id="main", story_type="main", paragraph_count=2,
        table_paragraph_count=0,
    )
    assert sample.__class__.__module__ == "docxtool.sdk.models"
    assert pickle.loads(pickle.dumps(sample)) == sample


def test_canonical_modules_never_import_backward_from_compatibility_facades():
    targets = {
        "src/apps/paper/engine/writing": ("docx_writer",),
        "src/docxtool/sdk/contracts": ("sdk.models",),
        "src/apps/wps/control/routes": ("control.server",),
        "src/apps/wps/control/transactions": ("document_transaction",),
    }
    for folder, disallowed in targets.items():
        for path in (ROOT / folder).glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    namespace = node.module or ""
                    assert not any(bad in namespace for bad in disallowed), path


def test_wps_classic_script_load_order_and_distributable_module_names():
    app_root = ROOT / "src/apps/wps"
    bootstrap = (app_root / "main.js").read_text(encoding="utf-8")
    assert bootstrap.index('loadScript("host_runtime/roles.js"') < bootstrap.index(
        'loadScript("host_runtime/diagnostics.js"'
    ) < bootstrap.index('loadScript("host_runtime/quick_styles.js"') < bootstrap.index('loadScript("host-runtime.js"')
    pane = (app_root / "taskpane.html").read_text(encoding="utf-8")
    assert pane.index('load("./taskpane/modes.js?v=1","taskpane_modes")') < pane.index(
        'load("./taskpane.js?v='
    )
    # The TaskPane cache key changes on UI releases; load order is the stable contract.
    taskpane_version = pane.split('load("./taskpane.js?v=', 1)[1].split('"', 1)[0]
    assert taskpane_version.isdecimal() and int(taskpane_version) > 0
    for relative in (
        "host_runtime/roles.js", "host_runtime/diagnostics.js",
        "host_runtime/quick_styles.js", "taskpane/modes.js",
    ):
        assert (app_root / relative).is_file()

def test_control_routes_keep_separate_business_and_bridge_owners():
    from apps.wps.control.routes import bridge, business, dispatch

    assert dispatch.dispatch_bridge_request is bridge.dispatch_bridge_request
    assert dispatch.dispatch_business is business.dispatch_business
    assert bridge.dispatch_bridge_request.__module__.endswith(".routes.bridge")
    assert business.dispatch_business.__module__.endswith(".routes.business")






def test_official_service_and_wps_profile_have_one_owner_with_legacy_imports():
    from docxtool.application import official_document as legacy_service
    from docxtool.document import official_service
    from docxtool.document.configuration import wps_profile
    from docxtool.wps_server import format_config as legacy_profile

    assert legacy_service.format_official_document is official_service.format_official_document
    assert legacy_service.recognize_official_document is official_service.recognize_official_document
    assert legacy_service.OfficialDocumentStageError is official_service.OfficialDocumentStageError
    assert legacy_profile.execution_profile is wps_profile.execution_profile
    assert legacy_profile.load_active_format_profile is wps_profile.load_active_format_profile
    assert official_service.format_official_document.__module__ == "docxtool.document.official_service"
    assert wps_profile.execution_profile.__module__ == "docxtool.document.configuration.wps_profile"
