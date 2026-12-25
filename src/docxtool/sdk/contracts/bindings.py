"""SDK contract component: bindings. Public imports remain sdk.models."""

from __future__ import annotations

from ..constants import HOST_TEXT_CONTRACT_VERSION
from ..constants import INTEGRATION_CONTRACT_VERSION
from ..constants import OFFSET_ENCODING
from ..constants import RECOGNITION_BINDING_SCHEMA_VERSION
from ..constants import RECOMMENDED_ACTIONS
from ..constants import SOURCE_LOCATOR_VERSION
from ..errors import InvalidRecognitionBindingError
from .primitives import _optional_int
from .primitives import _stable_preconditions
from .primitives import _tuple_str
from .primitives import stable_id
from dataclasses import dataclass
from dataclasses import field
from typing import Any
from typing import Dict
from typing import Mapping
from typing import Optional
from typing import Sequence
from typing import Tuple

@dataclass(frozen=True)
class BoundRecognitionBlock:
    """Verified host-text binding for one block; no editor range is implied.

    confirmed/review/unresolved 只描述 SDK 对文本快照的定位结果。即使状态为
    confirmed，也只是要求宿主执行 ``verify_host_range``；SDK 不拥有 WPS、
    Office.js 或 VSTO 的编辑 Range。
    """

    block_index: int
    physical_paragraph_index: Optional[int]
    host_paragraph_index: Optional[int]
    binding_status: str
    binding_confidence: float
    binding_evidence: Tuple[str, ...]
    binding_warnings: Tuple[str, ...]
    host_raw_start_utf16: Optional[int]
    host_raw_end_utf16: Optional[int]
    host_canonical_start_utf16: Optional[int]
    host_canonical_end_utf16: Optional[int]
    block_id: str = ""
    physical_group_id: str = ""
    host_paragraph_id: Optional[str] = None
    story_id: Optional[str] = None
    story_type: Optional[str] = None
    recommended_action: str = "skip"
    preconditions: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        recommended_action = self.recommended_action
        if recommended_action not in RECOMMENDED_ACTIONS:
            recommended_action = "skip"
        value = {
            "block_id": self.block_id,
            "block_index": self.block_index,
            "physical_group_id": self.physical_group_id,
            "binding": {
                "status": self.binding_status,
                "confidence": self.binding_confidence,
                "evidence": list(self.binding_evidence),
                "warnings": list(self.binding_warnings),
                "recommended_action": recommended_action,
            },
            "host_target": {
                "host_paragraph_id": self.host_paragraph_id,
                "host_paragraph_index": self.host_paragraph_index,
                "story_id": self.story_id,
                "story_type": self.story_type,
                "raw_span": {
                    "start": self.host_raw_start_utf16,
                    "end": self.host_raw_end_utf16,
                    "coordinate_system": "host_snapshot_raw_text",
                    "encoding": OFFSET_ENCODING,
                },
                "canonical_span": {
                    "start": self.host_canonical_start_utf16,
                    "end": self.host_canonical_end_utf16,
                    "coordinate_system": "host_snapshot_canonical_text",
                    "encoding": OFFSET_ENCODING,
                },
            },
            "preconditions": dict(self.preconditions),
            # Compatibility aliases retained for existing callers.
            "physical_paragraph_index": self.physical_paragraph_index,
            "host_paragraph_index": self.host_paragraph_index,
            "binding_status": self.binding_status,
            "binding_confidence": self.binding_confidence,
            "binding_evidence": list(self.binding_evidence),
            "binding_warnings": list(self.binding_warnings),
            "host_raw_start_utf16": self.host_raw_start_utf16,
            "host_raw_end_utf16": self.host_raw_end_utf16,
            "host_canonical_start_utf16": self.host_canonical_start_utf16,
            "host_canonical_end_utf16": self.host_canonical_end_utf16,
            "host_coordinate_system": "host_snapshot_raw_text_utf16",
            "host_canonical_coordinate_system": "host_snapshot_canonical_text_utf16",
        }
        return value

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "BoundRecognitionBlock":
        if not isinstance(value, Mapping):
            raise InvalidRecognitionBindingError("binding.blocks[] 必须是 JSON 对象")
        binding = value.get("binding") if isinstance(value.get("binding"), Mapping) else {}
        target = value.get("host_target") if isinstance(value.get("host_target"), Mapping) else {}
        raw_span = target.get("raw_span") if isinstance(target.get("raw_span"), Mapping) else {}
        canonical_span = target.get("canonical_span") if isinstance(target.get("canonical_span"), Mapping) else {}
        return cls(
            block_id=str(value.get("block_id", "") or ""),
            block_index=int(value.get("block_index", 0) or 0),
            physical_group_id=str(value.get("physical_group_id", "") or ""),
            physical_paragraph_index=_optional_int(value.get("physical_paragraph_index")),
            host_paragraph_index=_optional_int(target.get("host_paragraph_index", value.get("host_paragraph_index"))),
            host_paragraph_id=(
                str(target.get("host_paragraph_id"))
                if target.get("host_paragraph_id") is not None
                else None
            ),
            story_id=str(target.get("story_id")) if target.get("story_id") is not None else None,
            story_type=str(target.get("story_type")) if target.get("story_type") is not None else None,
            binding_status=str(binding.get("status", value.get("binding_status", "unresolved")) or ""),
            binding_confidence=float(binding.get("confidence", value.get("binding_confidence", 0.0)) or 0.0),
            binding_evidence=_tuple_str(binding.get("evidence", value.get("binding_evidence", ()))),
            binding_warnings=_tuple_str(binding.get("warnings", value.get("binding_warnings", ()))),
            recommended_action=str(binding.get("recommended_action", value.get("recommended_action", "skip")) or ""),
            host_raw_start_utf16=_optional_int(raw_span.get("start", value.get("host_raw_start_utf16"))),
            host_raw_end_utf16=_optional_int(raw_span.get("end", value.get("host_raw_end_utf16"))),
            host_canonical_start_utf16=_optional_int(
                canonical_span.get("start", value.get("host_canonical_start_utf16"))
            ),
            host_canonical_end_utf16=_optional_int(
                canonical_span.get("end", value.get("host_canonical_end_utf16"))
            ),
            preconditions=dict(value.get("preconditions", {}) or {}),
        )


@dataclass(frozen=True)
class PhysicalParagraphBinding:
    """Alignment state for one source physical paragraph group."""

    source_physical_paragraph_index: int
    host_paragraph_index: Optional[int]
    status: str
    score: int
    candidate_host_paragraph_indexes: Tuple[int, ...]
    evidence: Tuple[str, ...]
    warnings: Tuple[str, ...]
    physical_group_id: str = ""
    host_paragraph_id: Optional[str] = None
    candidate_host_paragraph_ids: Tuple[str, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "physical_group_id": self.physical_group_id,
            "source_physical_paragraph_index": self.source_physical_paragraph_index,
            "host_paragraph_id": self.host_paragraph_id,
            "host_paragraph_index": self.host_paragraph_index,
            "status": self.status,
            "score": self.score,
            "candidate_host_paragraph_ids": list(self.candidate_host_paragraph_ids),
            "candidate_host_paragraph_indexes": list(self.candidate_host_paragraph_indexes),
            "evidence": list(self.evidence),
            "warnings": list(self.warnings),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "PhysicalParagraphBinding":
        if not isinstance(value, Mapping):
            raise InvalidRecognitionBindingError("physical_paragraphs[] 必须是 JSON 对象")
        return cls(
            physical_group_id=str(value.get("physical_group_id", "") or ""),
            source_physical_paragraph_index=int(value.get("source_physical_paragraph_index", 0) or 0),
            host_paragraph_id=(
                str(value.get("host_paragraph_id")) if value.get("host_paragraph_id") is not None else None
            ),
            host_paragraph_index=_optional_int(value.get("host_paragraph_index")),
            status=str(value.get("status", "unresolved") or ""),
            score=int(value.get("score", 0) or 0),
            candidate_host_paragraph_ids=tuple(str(item) for item in value.get("candidate_host_paragraph_ids", ())),
            candidate_host_paragraph_indexes=tuple(
                int(item) for item in value.get("candidate_host_paragraph_indexes", ())
            ),
            evidence=_tuple_str(value.get("evidence", ())),
            warnings=_tuple_str(value.get("warnings", ())),
        )


@dataclass(frozen=True)
class RecognitionBinding:
    """Result of binding a recognition plan to a local host snapshot.

    binding_id 汇总 plan、snapshot、文档版本、目标段落、span、状态和写入
    前置条件。任何子片段范围、哈希、状态或宿主快照变化都会改变该 ID，
    使宿主能在事务开始前发现陈旧绑定。
    """

    locator_version: str
    source_sha256: str
    host_type: str
    document_identity: Optional[str]
    host_text_contract_version: str
    blocks: Tuple[BoundRecognitionBlock, ...]
    physical_paragraphs: Tuple[PhysicalParagraphBinding, ...]
    schema_version: str = RECOGNITION_BINDING_SCHEMA_VERSION
    integration_contract_version: str = INTEGRATION_CONTRACT_VERSION
    binding_id: str = ""
    plan_id: str = ""
    snapshot_id: str = ""
    document_revision: Optional[str] = None
    offset_encoding: str = OFFSET_ENCODING

    def __post_init__(self) -> None:
        binding_id = self.binding_id or stable_id(
            "bind",
            self.plan_id,
            self.snapshot_id,
            self.source_sha256,
            self.document_identity,
            self.document_revision,
            self.host_type,
            self.host_text_contract_version,
            self.offset_encoding,
            [
                (
                    item.block_id,
                    item.binding_status,
                    item.recommended_action,
                    item.host_paragraph_id,
                    item.host_paragraph_index,
                    item.story_id,
                    item.story_type,
                    item.host_raw_start_utf16,
                    item.host_raw_end_utf16,
                    item.host_canonical_start_utf16,
                    item.host_canonical_end_utf16,
                    _stable_preconditions(item.preconditions),
                )
                for item in self.blocks
            ],
            [
                (
                    item.physical_group_id,
                    item.status,
                    item.host_paragraph_id,
                    item.host_paragraph_index,
                    item.candidate_host_paragraph_ids,
                    item.warnings,
                )
                for item in self.physical_paragraphs
            ],
        )
        object.__setattr__(self, "binding_id", binding_id)

    def summary(self) -> Dict[str, int]:
        confirmed = sum(1 for item in self.blocks if item.binding_status == "confirmed")
        review = sum(1 for item in self.blocks if item.binding_status == "review")
        unresolved = sum(1 for item in self.blocks if item.binding_status == "unresolved")
        blocks_by_group: Dict[str, list[BoundRecognitionBlock]] = {}
        for block in self.blocks:
            blocks_by_group.setdefault(block.physical_group_id, []).append(block)
        complete_groups = 0
        for item in self.physical_paragraphs:
            group_blocks = blocks_by_group.get(item.physical_group_id, ())
            if item.status in {"matched_unique", "matched_review"} and group_blocks and all(
                block.binding_status in {"confirmed", "review"} for block in group_blocks
            ):
                complete_groups += 1
        incomplete_groups = len(self.physical_paragraphs) - complete_groups
        return {
            "total_blocks": len(self.blocks),
            "confirmed_blocks": confirmed,
            "review_blocks": review,
            "unresolved_blocks": unresolved,
            "complete_physical_groups": complete_groups,
            "incomplete_physical_groups": incomplete_groups,
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "integration_contract_version": self.integration_contract_version,
            "binding_id": self.binding_id,
            "plan_id": self.plan_id,
            "snapshot_id": self.snapshot_id,
            "source_sha256": self.source_sha256,
            "document_identity": self.document_identity,
            "document_revision": self.document_revision,
            "host": {"kind": self.host_type},
            "host_type": self.host_type,
            "contracts": {
                "source_locator_version": self.locator_version,
                "host_text_contract_version": self.host_text_contract_version,
                "offset_encoding": self.offset_encoding,
            },
            "summary": self.summary(),
            "physical_paragraphs": [item.to_dict() for item in self.physical_paragraphs],
            "blocks": [block.to_dict() for block in self.blocks],
            # Compatibility aliases retained for existing callers.
            "locator_version": self.locator_version,
            "host_text_contract_version": self.host_text_contract_version,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any], *, strict: bool = False) -> "RecognitionBinding":
        from ..validation import recognition_binding_from_dict as _validated_binding_from_dict

        return _validated_binding_from_dict(value, strict=strict)

    @classmethod
    def _from_dict_unchecked(cls, value: Mapping[str, Any], *, strict: bool = False) -> "RecognitionBinding":
        if not isinstance(value, Mapping):
            raise InvalidRecognitionBindingError("RecognitionBinding 必须是 JSON 对象")
        if strict and value.get("schema_version") != RECOGNITION_BINDING_SCHEMA_VERSION:
            raise InvalidRecognitionBindingError(
                "不支持的 RecognitionBinding 版本",
                code="UNSUPPORTED_SCHEMA_VERSION",
                details={"path": "schema_version"},
            )
        host = value.get("host") if isinstance(value.get("host"), Mapping) else {}
        contracts = value.get("contracts") if isinstance(value.get("contracts"), Mapping) else {}
        blocks_value = value.get("blocks")
        if not isinstance(blocks_value, Sequence) or isinstance(blocks_value, (str, bytes)):
            raise InvalidRecognitionBindingError("RecognitionBinding.blocks 必须是数组", details={"path": "blocks"})
        physical_value = value.get("physical_paragraphs", ())
        if not isinstance(physical_value, Sequence) or isinstance(physical_value, (str, bytes)):
            raise InvalidRecognitionBindingError(
                "RecognitionBinding.physical_paragraphs 必须是数组",
                details={"path": "physical_paragraphs"},
            )
        return cls(
            schema_version=str(value.get("schema_version", RECOGNITION_BINDING_SCHEMA_VERSION) or ""),
            integration_contract_version=str(
                value.get("integration_contract_version", INTEGRATION_CONTRACT_VERSION) or ""
            ),
            binding_id=str(value.get("binding_id", "") or ""),
            plan_id=str(value.get("plan_id", "") or ""),
            snapshot_id=str(value.get("snapshot_id", "") or ""),
            source_sha256=str(value.get("source_sha256", "") or ""),
            document_identity=(
                str(value.get("document_identity")) if value.get("document_identity") is not None else None
            ),
            document_revision=(
                str(value.get("document_revision")) if value.get("document_revision") is not None else None
            ),
            host_type=str(host.get("kind", value.get("host_type", "unknown")) or ""),
            locator_version=str(
                contracts.get("source_locator_version", value.get("locator_version", SOURCE_LOCATOR_VERSION)) or ""
            ),
            host_text_contract_version=str(
                contracts.get(
                    "host_text_contract_version",
                    value.get("host_text_contract_version", HOST_TEXT_CONTRACT_VERSION),
                )
                or ""
            ),
            offset_encoding=str(contracts.get("offset_encoding", OFFSET_ENCODING) or ""),
            physical_paragraphs=tuple(PhysicalParagraphBinding.from_dict(item) for item in physical_value),
            blocks=tuple(BoundRecognitionBlock.from_dict(item) for item in blocks_value),
        )
