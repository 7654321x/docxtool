"""WPS loopback adapters for the independent paper domain."""

from __future__ import annotations

from typing import Any

from apps.paper import PaperError, PaperService
from apps.paper.templates import list_templates


PAPER_GET_ROUTES = frozenset({"/v1/paper/templates"})
PAPER_POST_ROUTES = frozenset({"/v1/paper/analyze"})


def dispatch_paper_get(path: str) -> dict[str, Any]:
    if path != "/v1/paper/templates":
        raise PaperError("PAPER_ROUTE_NOT_FOUND")
    return {"templates": list_templates()}


def dispatch_paper_post(
    service: PaperService,
    path: str,
    body: dict[str, Any],
    *,
    request_id: str = "",
) -> dict[str, Any]:
    if path != "/v1/paper/analyze":
        raise PaperError("PAPER_ROUTE_NOT_FOUND")
    source_path = body.get("source_path")
    template_id = body.get("template_id")
    if not isinstance(source_path, str) or not source_path:
        raise PaperError("PAPER_SOURCE_PATH_REQUIRED")
    if not isinstance(template_id, str) or not template_id:
        raise PaperError("PAPER_TEMPLATE_REQUIRED")
    result = service.analyze(source_path, template_id)
    return {
        "template_id": result.template_id,
        "template_version": result.template_version,
        "paragraph_count": result.paragraph_count,
        "heading_count": result.heading_count,
        "warning_codes": list(result.warnings),
        "nodes": [
            {
                "node_id": node.node_id,
                "kind": node.kind.value,
                "paragraph_index": node.paragraph_index,
                "level": node.level,
                "confidence": node.confidence,
                "evidence": list(node.evidence),
                "parent_id": node.parent_id,
            }
            for node in result.nodes
        ],
    }


__all__ = [
    "PAPER_GET_ROUTES",
    "PAPER_POST_ROUTES",
    "dispatch_paper_get",
    "dispatch_paper_post",
]
