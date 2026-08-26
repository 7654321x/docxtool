"""WPS loopback adapters for the independent paper domain."""

from __future__ import annotations

from typing import Any

from apps.paper import PaperError, PaperService
from apps.paper.engine.config_loader import load_template_config_from_mapping
from apps.paper.profile_store import PaperProfileStore
from apps.paper.templates import DEFAULT_PAPER_TEMPLATE_ID, list_templates, template_details
from docxtool.sdk.binding import bind_physical_paragraphs


PAPER_GET_ROUTES = frozenset(
    {
        "/v1/paper/templates",
        "/v1/paper/template",
        "/v1/paper/profiles",
        "/v1/paper/profiles/active",
        "/v1/paper/profiles/detail",
    }
)
PAPER_POST_ROUTES = frozenset({"/v1/paper/analyze", "/v1/paper/bind"})
PAPER_PROFILE_POST_ROUTES = frozenset(
    {
        "/v1/paper/profiles/initialize",
        "/v1/paper/profiles/create",
        "/v1/paper/profiles/update",
        "/v1/paper/profiles/delete",
        "/v1/paper/profiles/select",
    }
)


def dispatch_paper_get(
    path: str,
    query: dict[str, str] | None = None,
    *,
    profile_store: PaperProfileStore | None = None,
    owner_id: str = "",
) -> dict[str, Any]:
    if path == "/v1/paper/templates":
        return {
            "default_template_id": DEFAULT_PAPER_TEMPLATE_ID,
            "templates": list_templates(),
        }
    if path == "/v1/paper/template":
        template_id = (query or {}).get("template_id", "")
        if not isinstance(template_id, str) or not template_id.strip():
            raise PaperError("PAPER_TEMPLATE_REQUIRED")
        return template_details(template_id)
    if path in {"/v1/paper/profiles", "/v1/paper/profiles/active"}:
        if profile_store is None:
            raise PaperError("PAPER_PROFILE_STORE_UNAVAILABLE")
        response = profile_store.response(owner_id)
        if path.endswith("/active"):
            return {
                "active_profile_id": response["active_profile_id"],
                "active_profile": response["active_profile"],
            }
        return response
    if path == "/v1/paper/profiles/detail":
        if profile_store is None:
            raise PaperError("PAPER_PROFILE_STORE_UNAVAILABLE")
        profile_id = (query or {}).get("profile_id", "").strip()
        if not profile_id:
            raise PaperError("PAPER_PROFILE_REQUIRED")
        return {"profile": profile_store.get(owner_id, profile_id)}
    raise PaperError("PAPER_ROUTE_NOT_FOUND")


def dispatch_paper_post(
    service: PaperService,
    path: str,
    body: dict[str, Any],
    *,
    request_id: str = "",
    profile_store: PaperProfileStore | None = None,
    owner_id: str = "",
) -> dict[str, Any]:
    if path in PAPER_PROFILE_POST_ROUTES:
        if profile_store is None:
            raise PaperError("PAPER_PROFILE_STORE_UNAVAILABLE")
        if path == "/v1/paper/profiles/initialize":
            return profile_store.initialize(owner_id)
        if path == "/v1/paper/profiles/create":
            return {
                "saved_profile": profile_store.create(
                    owner_id, body.get("name", ""), body.get("format_config")
                ),
                **profile_store.response(owner_id),
            }
        if path == "/v1/paper/profiles/update":
            revision = body.get("revision")
            if revision is not None and (
                isinstance(revision, bool) or not isinstance(revision, int)
            ):
                raise PaperError("PAPER_PROFILE_REVISION_INVALID")
            return {
                "saved_profile": profile_store.update(
                    owner_id,
                    str(body.get("profile_id", "")),
                    body.get("name", ""),
                    body.get("format_config"),
                    revision,
                ),
                **profile_store.response(owner_id),
            }
        if path == "/v1/paper/profiles/delete":
            return profile_store.delete(owner_id, str(body.get("profile_id", "")))
        return profile_store.select(owner_id, str(body.get("profile_id", "")))

    if path == "/v1/paper/bind":
        source_path = body.get("source_path")
        host_snapshot = body.get("host_snapshot")
        if not isinstance(source_path, str) or not source_path:
            raise PaperError("PAPER_SOURCE_PATH_REQUIRED")
        if not isinstance(host_snapshot, dict):
            raise PaperError("PAPER_HOST_SNAPSHOT_REQUIRED")
        source_paragraphs = service.source_physical_paragraphs(source_path)
        try:
            physical_bindings = bind_physical_paragraphs(
                source_paragraphs,
                host_snapshot,
            )
        except Exception as exc:
            raise PaperError("PAPER_BINDING_FAILED") from exc
        return {
            "source_paragraph_count": len(source_paragraphs),
            "matched_count": sum(
                item.status in {"matched_unique", "matched_review"}
                for item in physical_bindings
            ),
            "unresolved_count": sum(
                item.status == "unresolved" for item in physical_bindings
            ),
            "physical_paragraphs": [
                item.to_dict() for item in physical_bindings
            ],
        }

    if path != "/v1/paper/analyze":
        raise PaperError("PAPER_ROUTE_NOT_FOUND")
    source_path = body.get("source_path")
    template_id = body.get("template_id")
    if not isinstance(source_path, str) or not source_path:
        raise PaperError("PAPER_SOURCE_PATH_REQUIRED")
    if not isinstance(template_id, str) or not template_id:
        raise PaperError("PAPER_TEMPLATE_REQUIRED")
    profile_id = body.get("paper_profile_id")
    profile_revision = body.get("paper_profile_revision")
    if profile_revision is None:
        profile_revision = 0
    config = None
    if profile_id:
        if profile_store is None:
            raise PaperError("PAPER_PROFILE_STORE_UNAVAILABLE")
        if not isinstance(profile_id, str) or not profile_id.strip():
            raise PaperError("PAPER_PROFILE_REQUIRED")
        profile = profile_store.get(owner_id, profile_id)
        if profile_revision != profile["revision"]:
            raise PaperError("PAPER_PROFILE_CHANGED")
        template_id = profile["template_id"]
        config = load_template_config_from_mapping(
            profile["format_config"], source_path="<paper-profile>"
        )
    result = service.analyze(source_path, template_id, config=config)
    return {
        "template_id": result.template_id,
        "template_version": result.template_version,
        "paper_profile_id": str(profile_id or f"system:{template_id}"),
        "paper_profile_revision": int(profile_revision or 0),
        "paragraph_count": result.paragraph_count,
        "heading_count": result.heading_count,
        "warning_codes": list(result.warnings),
        "nodes": [
            {
                "node_id": node.node_id,
                "kind": node.kind.value,
                "paragraph_index": node.paragraph_index,
                "source_paragraph_index": node.source_paragraph_index,
                "level": node.level,
                "confidence": node.confidence,
                "evidence": list(node.evidence),
                "parent_id": node.parent_id,
            }
            for node in result.nodes
        ],
    }


def resolve_paper_profile(
    profile_store: PaperProfileStore,
    owner_id: str,
    profile_id: object,
    profile_revision: object,
):
    """Resolve and revalidate a profile for the document transaction."""
    if not isinstance(profile_id, str) or not profile_id.strip():
        raise PaperError("PAPER_PROFILE_REQUIRED")
    if profile_revision is None:
        profile_revision = 0
    profile = profile_store.get(owner_id, profile_id)
    if profile_revision != profile["revision"]:
        raise PaperError("PAPER_PROFILE_CHANGED")
    return (
        profile["template_id"],
        load_template_config_from_mapping(
            profile["format_config"], source_path="<paper-profile>"
        ),
        profile["revision"],
    )


__all__ = [
    "PAPER_GET_ROUTES",
    "PAPER_POST_ROUTES",
    "PAPER_PROFILE_POST_ROUTES",
    "dispatch_paper_get",
    "dispatch_paper_post",
    "resolve_paper_profile",
]
