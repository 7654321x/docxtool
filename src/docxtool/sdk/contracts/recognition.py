"""SDK contract component: recognition. Public imports remain sdk.models."""

from __future__ import annotations

from ..constants import HOST_TEXT_CONTRACT_VERSION
from ..constants import INTEGRATION_CONTRACT_VERSION
from ..constants import OFFSET_ENCODING
from ..constants import PROCESSING_MODES
from ..constants import RECOGNITION_MODES
from ..constants import RECOGNITION_PLAN_SCHEMA_VERSION
from ..constants import RECOGNITION_REQUEST_SCHEMA_VERSION
from ..constants import SOURCE_LOCATOR_VERSION
from ..errors import InvalidRecognitionPlanError
from ..errors import InvalidRequestError
from .primitives import _bool
from .primitives import _optional_int
from .primitives import _review_status
from .primitives import _tuple_str
from .primitives import mapping_digest
from .primitives import stable_id
from dataclasses import dataclass
from typing import Any
from typing import Dict
from typing import Mapping
from typing import Optional
from typing import Sequence
from typing import Tuple

@dataclass(frozen=True)
class RecognitionRequest:
    """Versioned recognition request for the Python module.

    该对象只描述识别策略和隐私开关，不接收宿主 Range，也不执行写回。
    ``include_raw_text`` 会强制启用 ``include_text``，因为 raw 片段只允许在
    本机离线链路中使用，不能被误当成默认联网响应。
    """

    schema_version: str = RECOGNITION_REQUEST_SCHEMA_VERSION
    processing_mode: str = "structural"
    recognition_mode: str = "authoritative"
    include_text: bool = False
    include_raw_text: bool = False
    format_config: Optional[Mapping[str, Any]] = None
    feature_overrides: Optional[Mapping[str, Any]] = None

    def __post_init__(self) -> None:
        if self.schema_version != RECOGNITION_REQUEST_SCHEMA_VERSION:
            raise InvalidRequestError(
                "不支持的识别请求版本",
                code="UNSUPPORTED_SCHEMA_VERSION",
                details={"path": "schema_version"},
            )
        if self.processing_mode not in PROCESSING_MODES:
            raise InvalidRequestError("processing_mode 不受支持", details={"path": "processing_mode"})
        if self.recognition_mode not in RECOGNITION_MODES:
            raise InvalidRequestError("recognition_mode 不受支持", details={"path": "recognition_mode"})
        if not isinstance(self.include_text, bool) or not isinstance(self.include_raw_text, bool):
            raise InvalidRequestError("include_text 和 include_raw_text 必须为布尔值")
        if self.include_raw_text and not self.include_text:
            object.__setattr__(self, "include_text", True)
        if self.format_config is not None and not isinstance(self.format_config, Mapping):
            raise InvalidRequestError("format_config 必须是 JSON 对象或 null", details={"path": "format_config"})
        if self.feature_overrides is not None and not isinstance(self.feature_overrides, Mapping):
            raise InvalidRequestError(
                "feature_overrides 必须是 JSON 对象或 null",
                details={"path": "feature_overrides"},
            )

    @classmethod
    def from_dict(cls, value: Mapping[str, Any], *, strict: bool = False) -> "RecognitionRequest":
        from ..validation import recognition_request_from_dict as _validated_request_from_dict

        return _validated_request_from_dict(value, strict=strict)

    @classmethod
    def _from_dict_unchecked(cls, value: Mapping[str, Any], *, strict: bool = False) -> "RecognitionRequest":
        if not isinstance(value, Mapping):
            raise InvalidRequestError("RecognitionRequest 必须是 JSON 对象")
        known = {
            "schema_version",
            "processing_mode",
            "recognition_mode",
            "include_text",
            "include_raw_text",
            "format_config",
            "feature_overrides",
        }
        if strict:
            extra = sorted(set(value) - known)
            if extra:
                raise InvalidRequestError("RecognitionRequest 包含未知字段", details={"path": extra[0]})
        return cls(
            schema_version=str(value.get("schema_version", RECOGNITION_REQUEST_SCHEMA_VERSION)),
            processing_mode=str(value.get("processing_mode", "structural") or "structural"),
            recognition_mode=str(value.get("recognition_mode", "authoritative") or "authoritative"),
            include_text=_bool(value.get("include_text"), path="include_text"),
            include_raw_text=_bool(value.get("include_raw_text"), path="include_raw_text"),
            format_config=value.get("format_config"),
            feature_overrides=value.get("feature_overrides"),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "processing_mode": self.processing_mode,
            "recognition_mode": self.recognition_mode,
            "include_text": self.include_text,
            "include_raw_text": self.include_raw_text,
            "format_config": dict(self.format_config) if self.format_config is not None else None,
            "feature_overrides": dict(self.feature_overrides) if self.feature_overrides is not None else None,
        }

    def digest(self) -> str:
        return mapping_digest(self.to_dict())


@dataclass(frozen=True)
class ReviewItem:
    """A non-sensitive recognition decision that should be surfaced for review."""

    block_index: int
    source_paragraph_index: Optional[int]
    final_type: str
    level: str
    confidence: float
    reasons: Tuple[str, ...]
    evidence: Tuple[str, ...]
    block_id: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "block_id": self.block_id,
            "block_index": self.block_index,
            "source_paragraph_index": self.source_paragraph_index,
            "final_type": self.final_type,
            "level": self.level,
            "confidence": self.confidence,
            "reasons": list(self.reasons),
            "evidence": list(self.evidence),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ReviewItem":
        if not isinstance(value, Mapping):
            raise InvalidRecognitionPlanError("review_items[] 必须是 JSON 对象")
        return cls(
            block_id=str(value.get("block_id", "") or ""),
            block_index=int(value.get("block_index", 0) or 0),
            source_paragraph_index=_optional_int(value.get("source_paragraph_index")),
            final_type=str(value.get("final_type", "") or ""),
            level=str(value.get("level", "review") or "review"),
            confidence=float(value.get("confidence", 0.0) or 0.0),
            reasons=_tuple_str(value.get("reasons", ())),
            evidence=_tuple_str(value.get("evidence", ())),
        )


@dataclass(frozen=True)
class RecognitionBlock:
    """One recognized document block with stable source anchors."""

    block_index: int
    source_paragraph_index: Optional[int]
    physical_paragraph_index: Optional[int]
    physical_occurrence_index: int
    physical_text_sha256: str
    physical_canonical_text_sha256: str
    physical_text_length_utf16: int
    physical_canonical_text_length_utf16: int
    locator_version: str
    segment_index: int
    segment_count: int
    segment_count_total: int
    segment_count_located: int
    segment_count_confirmed: int
    raw_start_utf16: Optional[int]
    raw_end_utf16: Optional[int]
    canonical_start_utf16: Optional[int]
    canonical_end_utf16: Optional[int]
    range_start_utf16: Optional[int]
    range_end_utf16: Optional[int]
    locator_verified: bool
    source_locator_status: str
    source_locator_evidence: Tuple[str, ...]
    source_locator_warnings: Tuple[str, ...]
    kind: str
    type_id: str
    section: str
    text_sha256: str
    text_length_utf16: int
    previous_text_sha256: str
    next_text_sha256: str
    format_role: str
    review_level: str
    classification_confidence: float
    classification_evidence: Tuple[str, ...]
    review_reasons: Tuple[str, ...]
    raw_fragment_sha256: str
    canonical_fragment_sha256: str
    prefix_context_sha256: str
    suffix_context_sha256: str
    segment_format: Dict[str, Any]
    block_id: str = ""
    physical_group_id: str = ""
    recognized_text: Optional[str] = None
    raw_fragment_text: Optional[str] = None
    canonical_fragment_text: Optional[str] = None

    def with_ids(self, plan_id: str) -> "RecognitionBlock":
        group_parts = (
            plan_id,
            self.physical_paragraph_index,
            self.physical_occurrence_index,
            self.physical_text_sha256,
        )
        if self.physical_paragraph_index is None:
            group_parts += (self.block_index,)
        physical_group_id = self.physical_group_id or stable_id("pg", *group_parts)
        block_id = self.block_id or stable_id(
            "blk",
            plan_id,
            physical_group_id,
            self.segment_index,
            self.raw_fragment_sha256,
            self.canonical_fragment_sha256,
            self.type_id,
        )
        return RecognitionBlock(
            **{**self.__dict__, "block_id": block_id, "physical_group_id": physical_group_id}
        )

    def to_dict(self) -> Dict[str, Any]:
        classification_status = _review_status(self.review_level, self.source_locator_status)
        source_locator = {
            "status": self.source_locator_status,
            "verified": self.locator_verified,
            "version": self.locator_version,
            "physical_paragraph_index": self.physical_paragraph_index,
            "physical_occurrence_index": self.physical_occurrence_index,
            "physical_raw_text_sha256": self.physical_text_sha256,
            "physical_canonical_text_sha256": self.physical_canonical_text_sha256,
            "physical_text_length_utf16": self.physical_text_length_utf16,
            "physical_canonical_text_length_utf16": self.physical_canonical_text_length_utf16,
            "raw_span": {
                "start": self.raw_start_utf16,
                "end": self.raw_end_utf16,
                "coordinate_system": "source_raw_text",
                "encoding": OFFSET_ENCODING,
            },
            "canonical_span": {
                "start": self.canonical_start_utf16,
                "end": self.canonical_end_utf16,
                "coordinate_system": "source_canonical_text",
                "encoding": OFFSET_ENCODING,
            },
            "raw_fragment_sha256": self.raw_fragment_sha256,
            "canonical_fragment_sha256": self.canonical_fragment_sha256,
            "prefix_context_sha256": self.prefix_context_sha256,
            "suffix_context_sha256": self.suffix_context_sha256,
            "evidence": list(self.source_locator_evidence),
            "warnings": list(self.source_locator_warnings),
        }
        value = {
            "block_id": self.block_id,
            "block_index": self.block_index,
            "physical_group_id": self.physical_group_id,
            "semantic": {
                "kind": self.kind,
                "type_id": self.type_id,
                "section": self.section,
                "format_role": self.format_role,
            },
            "classification": {
                "status": classification_status,
                "confidence": self.classification_confidence,
                "evidence": list(self.classification_evidence),
                "review_level": self.review_level,
                "review_reasons": list(self.review_reasons),
            },
            "segment": {
                "index": self.segment_index,
                "count": self.segment_count,
                "count_total": self.segment_count_total,
                "count_located": self.segment_count_located,
                "count_confirmed": self.segment_count_confirmed,
            },
            "source_locator": source_locator,
            "format_features": dict(self.segment_format),
            "text": {
                "recognized_text": self.recognized_text,
                "raw_fragment_text": self.raw_fragment_text,
                "canonical_fragment_text": self.canonical_fragment_text,
            },
            # Compatibility aliases retained for existing callers.
            "source_paragraph_index": self.source_paragraph_index,
            "physical_paragraph_index": self.physical_paragraph_index,
            "physical_occurrence_index": self.physical_occurrence_index,
            "physical_text_sha256": self.physical_text_sha256,
            "physical_canonical_text_sha256": self.physical_canonical_text_sha256,
            "physical_text_length_utf16": self.physical_text_length_utf16,
            "physical_canonical_text_length_utf16": self.physical_canonical_text_length_utf16,
            "locator_version": self.locator_version,
            "segment_index": self.segment_index,
            "segment_count": self.segment_count,
            "segment_count_total": self.segment_count_total,
            "segment_count_located": self.segment_count_located,
            "segment_count_confirmed": self.segment_count_confirmed,
            "raw_start_utf16": self.raw_start_utf16,
            "raw_end_utf16": self.raw_end_utf16,
            "canonical_start_utf16": self.canonical_start_utf16,
            "canonical_end_utf16": self.canonical_end_utf16,
            "range_start_utf16": self.range_start_utf16,
            "range_end_utf16": self.range_end_utf16,
            "range_coordinate_system": "source_raw_text_utf16",
            "offset_encoding": OFFSET_ENCODING,
            "locator_verified": self.locator_verified,
            "source_locator_status": self.source_locator_status,
            "source_locator_evidence": list(self.source_locator_evidence),
            "source_locator_warnings": list(self.source_locator_warnings),
            "kind": self.kind,
            "type_id": self.type_id,
            "section": self.section,
            "text_sha256": self.text_sha256,
            "text_length_utf16": self.text_length_utf16,
            "previous_text_sha256": self.previous_text_sha256,
            "next_text_sha256": self.next_text_sha256,
            "format_role": self.format_role,
            "review_level": self.review_level,
            "classification_confidence": self.classification_confidence,
            "classification_evidence": list(self.classification_evidence),
            "review_reasons": list(self.review_reasons),
            "raw_fragment_sha256": self.raw_fragment_sha256,
            "canonical_fragment_sha256": self.canonical_fragment_sha256,
            "prefix_context_sha256": self.prefix_context_sha256,
            "suffix_context_sha256": self.suffix_context_sha256,
            "segment_format": dict(self.segment_format),
        }
        if self.recognized_text is not None:
            value["recognized_text"] = self.recognized_text
        if self.raw_fragment_text is not None:
            value["raw_fragment_text"] = self.raw_fragment_text
        if self.canonical_fragment_text is not None:
            value["canonical_fragment_text"] = self.canonical_fragment_text
        return value

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "RecognitionBlock":
        if not isinstance(value, Mapping):
            raise InvalidRecognitionPlanError("blocks[] 必须是 JSON 对象")
        semantic = value.get("semantic") if isinstance(value.get("semantic"), Mapping) else {}
        classification = value.get("classification") if isinstance(value.get("classification"), Mapping) else {}
        segment = value.get("segment") if isinstance(value.get("segment"), Mapping) else {}
        locator = value.get("source_locator") if isinstance(value.get("source_locator"), Mapping) else {}
        raw_span = locator.get("raw_span") if isinstance(locator.get("raw_span"), Mapping) else {}
        canonical_span = locator.get("canonical_span") if isinstance(locator.get("canonical_span"), Mapping) else {}
        text = value.get("text") if isinstance(value.get("text"), Mapping) else {}
        return cls(
            block_id=str(value.get("block_id", "") or ""),
            block_index=int(value.get("block_index", 0) or 0),
            physical_group_id=str(value.get("physical_group_id", "") or ""),
            source_paragraph_index=_optional_int(value.get("source_paragraph_index")),
            physical_paragraph_index=_optional_int(
                locator.get("physical_paragraph_index", value.get("physical_paragraph_index"))
            ),
            physical_occurrence_index=int(
                locator.get("physical_occurrence_index", value.get("physical_occurrence_index", 0)) or 0
            ),
            physical_text_sha256=str(
                locator.get("physical_raw_text_sha256", value.get("physical_text_sha256", "")) or ""
            ),
            physical_canonical_text_sha256=str(
                locator.get(
                    "physical_canonical_text_sha256",
                    value.get("physical_canonical_text_sha256", ""),
                )
                or ""
            ),
            physical_text_length_utf16=int(
                locator.get("physical_text_length_utf16", value.get("physical_text_length_utf16", 0)) or 0
            ),
            physical_canonical_text_length_utf16=int(
                locator.get(
                    "physical_canonical_text_length_utf16",
                    value.get("physical_canonical_text_length_utf16", 0),
                )
                or 0
            ),
            locator_version=str(locator.get("version", value.get("locator_version", SOURCE_LOCATOR_VERSION)) or ""),
            segment_index=int(segment.get("index", value.get("segment_index", 0)) or 0),
            segment_count=int(segment.get("count", value.get("segment_count", 0)) or 0),
            segment_count_total=int(segment.get("count_total", value.get("segment_count_total", 0)) or 0),
            segment_count_located=int(segment.get("count_located", value.get("segment_count_located", 0)) or 0),
            segment_count_confirmed=int(segment.get("count_confirmed", value.get("segment_count_confirmed", 0)) or 0),
            raw_start_utf16=_optional_int(raw_span.get("start", value.get("raw_start_utf16"))),
            raw_end_utf16=_optional_int(raw_span.get("end", value.get("raw_end_utf16"))),
            canonical_start_utf16=_optional_int(canonical_span.get("start", value.get("canonical_start_utf16"))),
            canonical_end_utf16=_optional_int(canonical_span.get("end", value.get("canonical_end_utf16"))),
            range_start_utf16=_optional_int(value.get("range_start_utf16", raw_span.get("start"))),
            range_end_utf16=_optional_int(value.get("range_end_utf16", raw_span.get("end"))),
            locator_verified=_bool(
                locator.get("verified", value.get("locator_verified")),
                path="source_locator.verified",
            ),
            source_locator_status=str(locator.get("status", value.get("source_locator_status", "unresolved")) or ""),
            source_locator_evidence=_tuple_str(locator.get("evidence", value.get("source_locator_evidence", ()))),
            source_locator_warnings=_tuple_str(locator.get("warnings", value.get("source_locator_warnings", ()))),
            kind=str(semantic.get("kind", value.get("kind", "paragraph")) or ""),
            type_id=str(semantic.get("type_id", value.get("type_id", "unknown")) or ""),
            section=str(semantic.get("section", value.get("section", "body")) or ""),
            text_sha256=str(value.get("text_sha256", "") or ""),
            text_length_utf16=int(value.get("text_length_utf16", 0) or 0),
            previous_text_sha256=str(value.get("previous_text_sha256", "") or ""),
            next_text_sha256=str(value.get("next_text_sha256", "") or ""),
            format_role=str(semantic.get("format_role", value.get("format_role", "body")) or ""),
            review_level=str(classification.get("review_level", value.get("review_level", "confirmed")) or ""),
            classification_confidence=float(
                classification.get("confidence", value.get("classification_confidence", 0.0)) or 0.0
            ),
            classification_evidence=_tuple_str(
                classification.get("evidence", value.get("classification_evidence", ()))
            ),
            review_reasons=_tuple_str(
                classification.get("review_reasons", value.get("review_reasons", ()))
            ),
            raw_fragment_sha256=str(
                locator.get("raw_fragment_sha256", value.get("raw_fragment_sha256", "")) or ""
            ),
            canonical_fragment_sha256=str(
                locator.get("canonical_fragment_sha256", value.get("canonical_fragment_sha256", "")) or ""
            ),
            prefix_context_sha256=str(
                locator.get("prefix_context_sha256", value.get("prefix_context_sha256", "")) or ""
            ),
            suffix_context_sha256=str(
                locator.get("suffix_context_sha256", value.get("suffix_context_sha256", "")) or ""
            ),
            segment_format=dict(value.get("format_features", value.get("segment_format", {})) or {}),
            recognized_text=text.get("recognized_text", value.get("recognized_text")),
            raw_fragment_text=text.get("raw_fragment_text", value.get("raw_fragment_text")),
            canonical_fragment_text=text.get("canonical_fragment_text", value.get("canonical_fragment_text")),
        )


@dataclass(frozen=True)
class RecognitionPlan:
    """Versioned, read-only recognition result for a DOCX snapshot.

    plan 是“从 DOCX 快照得到的结构判断”，不是可直接应用到 WPS/Word 的
    命令。稳定 plan_id 绑定源文件哈希、识别引擎、包版本、定位契约和请求
    摘要；任一关键输入变化都应得到新 ID，防止宿主复用过期计划。
    """

    schema_version: str
    engine_version: str
    package_version: str
    locator_version: str
    host_text_contract_version: str
    source_sha256: str
    processing_mode: str
    recognition_mode: str
    document_mode: str
    document_mode_confidence: float
    blocks: Tuple[RecognitionBlock, ...]
    review_items: Tuple[ReviewItem, ...]
    plan_id: str = ""
    integration_contract_version: str = INTEGRATION_CONTRACT_VERSION
    request_digest: str = ""
    source_media_type: str = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    text_included: bool = False
    raw_text_included: bool = False

    def __post_init__(self) -> None:
        plan_id = self.plan_id or stable_id(
            "plan",
            self.source_sha256,
            self.integration_contract_version,
            self.schema_version,
            self.engine_version,
            self.package_version,
            self.locator_version,
            self.host_text_contract_version,
            OFFSET_ENCODING,
            self.processing_mode,
            self.recognition_mode,
            self.request_digest,
        )
        blocks = tuple(block.with_ids(plan_id) for block in self.blocks)
        block_by_id = {block.block_id: block for block in blocks}
        block_by_index = {block.block_index: block for block in blocks}
        review_items = []
        for item in self.review_items:
            block = block_by_id.get(item.block_id) if item.block_id else block_by_index.get(item.block_index)
            review_items.append(
                ReviewItem(
                    block_id=item.block_id or (block.block_id if block else ""),
                    block_index=block.block_index if block else item.block_index,
                    source_paragraph_index=item.source_paragraph_index,
                    final_type=item.final_type,
                    level=item.level,
                    confidence=item.confidence,
                    reasons=item.reasons,
                    evidence=item.evidence,
                )
            )
        object.__setattr__(self, "plan_id", plan_id)
        object.__setattr__(self, "blocks", blocks)
        if self.review_items:
            object.__setattr__(self, "review_items", tuple(review_items))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "integration_contract_version": self.integration_contract_version,
            "plan_id": self.plan_id,
            "producer": {
                "package_version": self.package_version,
                "engine_version": self.engine_version,
            },
            "source": {
                "media_type": self.source_media_type,
                "sha256": self.source_sha256,
                "text_included": self.text_included,
                "raw_text_included": self.raw_text_included,
            },
            "contracts": {
                "source_locator_version": self.locator_version,
                "host_text_contract_version": self.host_text_contract_version,
                "offset_encoding": OFFSET_ENCODING,
            },
            "recognition": {
                "processing_mode": self.processing_mode,
                "recognition_mode": self.recognition_mode,
                "document_mode": self.document_mode,
                "document_mode_confidence": self.document_mode_confidence,
                "request_digest": self.request_digest,
            },
            "blocks": [block.to_dict() for block in self.blocks],
            "review_items": [item.to_dict() for item in self.review_items],
            # Compatibility aliases retained for existing callers.
            "engine_version": self.engine_version,
            "package_version": self.package_version,
            "locator_version": self.locator_version,
            "host_text_contract_version": self.host_text_contract_version,
            "source_sha256": self.source_sha256,
            "processing_mode": self.processing_mode,
            "recognition_mode": self.recognition_mode,
            "document_mode": self.document_mode,
            "document_mode_confidence": self.document_mode_confidence,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any], *, strict: bool = False) -> "RecognitionPlan":
        from ..validation import recognition_plan_from_dict as _validated_plan_from_dict

        return _validated_plan_from_dict(value, strict=strict)

    @classmethod
    def _from_dict_unchecked(cls, value: Mapping[str, Any], *, strict: bool = False) -> "RecognitionPlan":
        if not isinstance(value, Mapping):
            raise InvalidRecognitionPlanError("RecognitionPlan 必须是 JSON 对象")
        if strict and value.get("schema_version") != RECOGNITION_PLAN_SCHEMA_VERSION:
            raise InvalidRecognitionPlanError(
                "不支持的 RecognitionPlan 版本",
                code="UNSUPPORTED_SCHEMA_VERSION",
                details={"path": "schema_version"},
            )
        producer = value.get("producer") if isinstance(value.get("producer"), Mapping) else {}
        source = value.get("source") if isinstance(value.get("source"), Mapping) else {}
        contracts = value.get("contracts") if isinstance(value.get("contracts"), Mapping) else {}
        recognition = value.get("recognition") if isinstance(value.get("recognition"), Mapping) else {}
        blocks_value = value.get("blocks")
        if not isinstance(blocks_value, Sequence) or isinstance(blocks_value, (str, bytes)):
            raise InvalidRecognitionPlanError("RecognitionPlan.blocks 必须是数组", details={"path": "blocks"})
        blocks = tuple(RecognitionBlock.from_dict(item) for item in blocks_value)
        review_items = tuple(
            ReviewItem.from_dict(item)
            for item in value.get("review_items", ())
            if isinstance(item, Mapping)
        )
        return cls(
            schema_version=str(value.get("schema_version", RECOGNITION_PLAN_SCHEMA_VERSION) or ""),
            integration_contract_version=str(
                value.get("integration_contract_version", INTEGRATION_CONTRACT_VERSION) or ""
            ),
            plan_id=str(value.get("plan_id", "") or ""),
            engine_version=str(producer.get("engine_version", value.get("engine_version", "")) or ""),
            package_version=str(producer.get("package_version", value.get("package_version", "")) or ""),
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
            source_sha256=str(source.get("sha256", value.get("source_sha256", "")) or ""),
            source_media_type=str(
                source.get(
                    "media_type",
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
                or ""
            ),
            text_included=_bool(source.get("text_included"), path="source.text_included"),
            raw_text_included=_bool(source.get("raw_text_included"), path="source.raw_text_included"),
            processing_mode=str(recognition.get("processing_mode", value.get("processing_mode", "")) or ""),
            recognition_mode=str(recognition.get("recognition_mode", value.get("recognition_mode", "")) or ""),
            document_mode=str(recognition.get("document_mode", value.get("document_mode", "unknown")) or ""),
            document_mode_confidence=float(
                recognition.get(
                    "document_mode_confidence",
                    value.get("document_mode_confidence", 0.0),
                )
                or 0.0
            ),
            request_digest=str(recognition.get("request_digest", value.get("request_digest", "")) or ""),
            blocks=blocks,
            review_items=review_items,
        )
