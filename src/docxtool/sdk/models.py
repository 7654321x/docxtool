"""Public, JSON-safe SDK models for the host-neutral contract."""

from __future__ import annotations

# Re-export older SDK names as-is; import compatibility is an intentional API.
# ruff: noqa: F401
# Legacy contract models import boundary. Concrete implementations live in contracts/.
from .contracts.primitives import (
    _sha256_text as _sha256_text,
    stable_id as stable_id,
    mapping_digest as mapping_digest,
    _tuple_str as _tuple_str,
    _optional_int as _optional_int,
    _bool as _bool,
    _review_status as _review_status,
    _stable_preconditions as _stable_preconditions,
)
from .contracts.meta import (
    SdkManifest as SdkManifest,
    ValidationIssue as ValidationIssue,
    ValidationReport as ValidationReport,
    HostStorySummary as HostStorySummary,
    HostSnapshotSummary as HostSnapshotSummary,
)
from .contracts.recognition import (
    RecognitionRequest as RecognitionRequest,
    ReviewItem as ReviewItem,
    RecognitionBlock as RecognitionBlock,
    RecognitionPlan as RecognitionPlan,
)
from .contracts.host import (
    HostParagraph as HostParagraph,
    HostSnapshot as HostSnapshot,
    summarize_host_snapshot as summarize_host_snapshot,
)
from .contracts.bindings import (
    BoundRecognitionBlock as BoundRecognitionBlock,
    PhysicalParagraphBinding as PhysicalParagraphBinding,
    RecognitionBinding as RecognitionBinding,
)

from dataclasses import dataclass, field
import hashlib
import json
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from .constants import (
    BINDING_PRECONDITION_FIELDS,
    HOST_SNAPSHOT_SCHEMA_VERSION,
    HOST_TEXT_CONTRACT_VERSION,
    INTEGRATION_CONTRACT_VERSION,
    OFFSET_ENCODING,
    RECOGNITION_BINDING_SCHEMA_VERSION,
    RECOGNITION_MODES,
    RECOGNITION_PLAN_SCHEMA_VERSION,
    RECOGNITION_REQUEST_SCHEMA_VERSION,
    RECOMMENDED_ACTIONS,
    SOURCE_LOCATOR_VERSION,
    STORY_TYPES,
    PROCESSING_MODES,
)
from .errors import (
    InvalidHostSnapshotError,
    InvalidRecognitionBindingError,
    InvalidRecognitionPlanError,
    InvalidRequestError,
)














































def recognition_plan_from_dict(value: Mapping[str, Any], *, strict: bool = False) -> RecognitionPlan:
    from .validation import recognition_plan_from_dict as _validated_plan_from_dict

    return _validated_plan_from_dict(value, strict=strict)


def recognition_request_from_dict(value: Mapping[str, Any], *, strict: bool = False) -> RecognitionRequest:
    from .validation import recognition_request_from_dict as _validated_request_from_dict

    return _validated_request_from_dict(value, strict=strict)


def host_snapshot_from_dict(
    value: Mapping[str, Any],
    *,
    strict: bool = False,
    allow_legacy: bool = True,
) -> HostSnapshot:
    if allow_legacy and isinstance(value, Mapping) and not value.get("schema_version"):
        return HostSnapshot._from_dict_unchecked(value, strict=strict, allow_legacy=allow_legacy)
    from .validation import host_snapshot_from_dict as _validated_snapshot_from_dict

    return _validated_snapshot_from_dict(value, strict=strict)


def recognition_binding_from_dict(value: Mapping[str, Any], *, strict: bool = False) -> RecognitionBinding:
    from .validation import recognition_binding_from_dict as _validated_binding_from_dict

    return _validated_binding_from_dict(value, strict=strict)


def _recognition_plan_from_dict_unchecked(value: Mapping[str, Any], *, strict: bool = False) -> RecognitionPlan:
    return RecognitionPlan._from_dict_unchecked(value, strict=strict)


def _recognition_request_from_dict_unchecked(value: Mapping[str, Any], *, strict: bool = False) -> RecognitionRequest:
    return RecognitionRequest._from_dict_unchecked(value, strict=strict)


def _host_snapshot_from_dict_unchecked(
    value: Mapping[str, Any],
    *,
    strict: bool = False,
    allow_legacy: bool = True,
) -> HostSnapshot:
    return HostSnapshot._from_dict_unchecked(value, strict=strict, allow_legacy=allow_legacy)


def _recognition_binding_from_dict_unchecked(value: Mapping[str, Any], *, strict: bool = False) -> RecognitionBinding:
    return RecognitionBinding._from_dict_unchecked(value, strict=strict)



# Preserve historical pickle/module identity for external SDK consumers.
for _contract_type in (SdkManifest, ValidationIssue, ValidationReport, HostStorySummary, HostSnapshotSummary, RecognitionRequest, ReviewItem, RecognitionBlock, RecognitionPlan, HostParagraph, HostSnapshot, BoundRecognitionBlock, PhysicalParagraphBinding, RecognitionBinding):
    _contract_type.__module__ = __name__
del _contract_type
