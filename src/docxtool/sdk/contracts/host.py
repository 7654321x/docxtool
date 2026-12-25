"""SDK contract component: host. Public imports remain sdk.models."""

from __future__ import annotations

from ..constants import HOST_SNAPSHOT_SCHEMA_VERSION
from ..constants import HOST_TEXT_CONTRACT_VERSION
from ..constants import INTEGRATION_CONTRACT_VERSION
from ..constants import OFFSET_ENCODING
from ..constants import STORY_TYPES
from ..errors import InvalidHostSnapshotError
from .meta import HostSnapshotSummary
from .meta import HostStorySummary
from .primitives import _optional_int
from .primitives import _sha256_text
from .primitives import stable_id
from dataclasses import dataclass
from typing import Any
from typing import Dict
from typing import Mapping
from typing import Optional
from typing import Sequence
from typing import Tuple

@dataclass(frozen=True)
class HostParagraph:
    """A host-neutral physical paragraph snapshot supplied by an editor."""

    host_paragraph_index: int
    raw_text: str
    story_type: str = "main"
    is_in_table: bool = False
    host_paragraph_id: str = ""
    story_id: str = "main"
    story_paragraph_index: Optional[int] = None
    section_index: Optional[int] = None

    def __post_init__(self) -> None:
        host_id = self.host_paragraph_id or "{0}:{1:06d}".format(
            self.story_id or "main",
            self.host_paragraph_index,
        )
        story_index = self.story_paragraph_index
        if story_index is None:
            story_index = self.host_paragraph_index
        object.__setattr__(self, "host_paragraph_id", host_id)
        object.__setattr__(self, "story_paragraph_index", story_index)
        if self.story_type not in STORY_TYPES:
            object.__setattr__(self, "story_type", "unknown")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "host_paragraph_id": self.host_paragraph_id,
            "host_paragraph_index": self.host_paragraph_index,
            "story_id": self.story_id,
            "story_type": self.story_type,
            "story_paragraph_index": self.story_paragraph_index,
            "section_index": self.section_index,
            "is_in_table": self.is_in_table,
            "raw_text": self.raw_text,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any], ordinal: int) -> "HostParagraph":
        if not isinstance(value, Mapping) or not isinstance(value.get("raw_text"), str):
            raise InvalidHostSnapshotError(
                "每个 host paragraph 必须包含 raw_text 字符串",
                details={"path": "paragraphs[{0}].raw_text".format(ordinal)},
            )
        index = value.get("host_paragraph_index", ordinal)
        if not isinstance(index, int) or index < 0:
            raise InvalidHostSnapshotError(
                "host_paragraph_index 必须为非负整数",
                details={"path": "paragraphs[{0}].host_paragraph_index".format(ordinal)},
            )
        is_in_table = value.get("is_in_table", False)
        if not isinstance(is_in_table, bool):
            raise InvalidHostSnapshotError(
                "is_in_table 必须是 JSON boolean",
                details={
                    "path": "paragraphs[{0}].is_in_table".format(ordinal),
                    "actual_type": type(is_in_table).__name__,
                },
            )
        return cls(
            host_paragraph_id=str(value.get("host_paragraph_id", "") or ""),
            host_paragraph_index=index,
            raw_text=value["raw_text"],
            story_id=str(value.get("story_id", "main") or "main"),
            story_type=str(value.get("story_type", "main") or "main"),
            story_paragraph_index=_optional_int(value.get("story_paragraph_index")),
            section_index=_optional_int(value.get("section_index")),
            is_in_table=is_in_table,
        )


@dataclass(frozen=True)
class HostSnapshot:
    """A local editor snapshot used only to bind an existing recognition plan.

    HostSnapshot 是宿主在执行前采集的本地文本快照，必须包含真实 raw_text。
    它的段落 ID、文档版本和文本契约共同组成写入前置条件；绑定结果确认后，
    宿主仍需再次验证这些条件，才能调用自己的编辑 API。
    """

    host_type: str
    paragraphs: Tuple[HostParagraph, ...]
    document_identity: Optional[str] = None
    text_contract_version: str = HOST_TEXT_CONTRACT_VERSION
    schema_version: str = HOST_SNAPSHOT_SCHEMA_VERSION
    integration_contract_version: str = INTEGRATION_CONTRACT_VERSION
    snapshot_id: str = ""
    document_revision: Optional[str] = None
    host_version: Optional[str] = None
    host_platform: Optional[str] = None
    offset_encoding: str = OFFSET_ENCODING

    def __post_init__(self) -> None:
        snapshot_id = self.snapshot_id or stable_id(
            "snap",
            self.host_type,
            self.document_identity,
            self.document_revision,
            [
                (
                    item.host_paragraph_id,
                    item.host_paragraph_index,
                    item.story_id,
                    item.story_type,
                    _sha256_text(item.raw_text),
                )
                for item in self.paragraphs
            ],
        )
        object.__setattr__(self, "snapshot_id", snapshot_id)

    def to_dict(self, *, include_text: bool = True) -> Dict[str, Any]:
        if not include_text:
            return summarize_host_snapshot(self).to_dict()
        paragraphs = []
        for item in self.paragraphs:
            payload = item.to_dict()
            paragraphs.append(payload)
        return {
            "schema_version": self.schema_version,
            "integration_contract_version": self.integration_contract_version,
            "snapshot_id": self.snapshot_id,
            "document_identity": self.document_identity,
            "document_revision": self.document_revision,
            "host": {
                "kind": self.host_type,
                "version": self.host_version,
                "platform": self.host_platform,
            },
            "host_type": self.host_type,
            "text_contract_version": self.text_contract_version,
            "offset_encoding": self.offset_encoding,
            "paragraphs": paragraphs,
        }

    @classmethod
    def from_dict(
        cls,
        value: Mapping[str, Any],
        *,
        strict: bool = False,
        allow_legacy: bool = True,
    ) -> "HostSnapshot":
        from ..validation import host_snapshot_from_dict as _validated_snapshot_from_dict

        if allow_legacy and isinstance(value, Mapping) and not value.get("schema_version"):
            return cls._from_dict_unchecked(value, strict=strict, allow_legacy=allow_legacy)
        return _validated_snapshot_from_dict(value, strict=strict)

    @classmethod
    def _from_dict_unchecked(
        cls,
        value: Mapping[str, Any],
        *,
        strict: bool = False,
        allow_legacy: bool = True,
    ) -> "HostSnapshot":
        if isinstance(value, HostSnapshot):
            return value
        if not isinstance(value, Mapping):
            raise InvalidHostSnapshotError("HostSnapshot 必须是 JSON 对象")
        schema_version = str(value.get("schema_version", HOST_SNAPSHOT_SCHEMA_VERSION) or "")
        if strict and schema_version != HOST_SNAPSHOT_SCHEMA_VERSION:
            raise InvalidHostSnapshotError(
                "不支持的 HostSnapshot 版本",
                code="UNSUPPORTED_SCHEMA_VERSION",
                details={"path": "schema_version"},
            )
        if strict and not value.get("snapshot_id"):
            raise InvalidHostSnapshotError("snapshot_id 不能为空", details={"path": "snapshot_id"})
        if not allow_legacy and not value.get("snapshot_id"):
            raise InvalidHostSnapshotError("snapshot_id 不能为空", details={"path": "snapshot_id"})
        host = value.get("host") if isinstance(value.get("host"), Mapping) else {}
        host_type = str(host.get("kind", value.get("host_type", "unknown")) or "")
        if not host_type:
            raise InvalidHostSnapshotError("host.kind 必须为非空字符串", details={"path": "host.kind"})
        paragraphs_value = value.get("paragraphs")
        if not isinstance(paragraphs_value, Sequence) or isinstance(paragraphs_value, (str, bytes)):
            raise InvalidHostSnapshotError("host_snapshot.paragraphs 必须为段落数组", details={"path": "paragraphs"})
        paragraphs = tuple(HostParagraph.from_dict(item, ordinal) for ordinal, item in enumerate(paragraphs_value))
        ids = [item.host_paragraph_id for item in paragraphs]
        indexes = [item.host_paragraph_index for item in paragraphs]
        if len(ids) != len(set(ids)):
            raise InvalidHostSnapshotError("host_paragraph_id 不能重复", details={"path": "paragraphs"})
        if len(indexes) != len(set(indexes)):
            raise InvalidHostSnapshotError("host_paragraph_index 不能重复", details={"path": "paragraphs"})
        contract = str(value.get("text_contract_version", HOST_TEXT_CONTRACT_VERSION) or "")
        offset_encoding = str(value.get("offset_encoding", OFFSET_ENCODING) or "")
        return cls(
            schema_version=schema_version,
            integration_contract_version=str(
                value.get("integration_contract_version", INTEGRATION_CONTRACT_VERSION) or ""
            ),
            snapshot_id=str(value.get("snapshot_id", "") or ""),
            document_identity=(
                str(value.get("document_identity")) if value.get("document_identity") is not None else None
            ),
            document_revision=(
                str(value.get("document_revision")) if value.get("document_revision") is not None else None
            ),
            host_type=host_type,
            host_version=str(host.get("version")) if host.get("version") is not None else None,
            host_platform=str(host.get("platform")) if host.get("platform") is not None else None,
            text_contract_version=contract,
            offset_encoding=offset_encoding,
            paragraphs=paragraphs,
        )


def summarize_host_snapshot(snapshot: HostSnapshot | Mapping[str, Any]) -> HostSnapshotSummary:
    value = snapshot if isinstance(snapshot, HostSnapshot) else HostSnapshot.from_dict(
        snapshot,
        strict=True,
        allow_legacy=False,
    )
    stories: Dict[Tuple[str, str], list[int]] = {}
    for paragraph in value.paragraphs:
        key = (paragraph.story_id, paragraph.story_type)
        counts = stories.setdefault(key, [0, 0])
        counts[0] += 1
        if paragraph.is_in_table:
            counts[1] += 1
    story_summaries = tuple(
        HostStorySummary(
            story_id=story_id,
            story_type=story_type,
            paragraph_count=counts[0],
            table_paragraph_count=counts[1],
        )
        for (story_id, story_type), counts in sorted(stories.items())
    )
    return HostSnapshotSummary(
        summary_type="host-snapshot-summary-v1",
        snapshot_id=value.snapshot_id,
        integration_contract_version=value.integration_contract_version,
        text_contract_version=value.text_contract_version,
        offset_encoding=value.offset_encoding,
        host_type=value.host_type,
        document_identity=value.document_identity,
        document_revision=value.document_revision,
        paragraph_count=len(value.paragraphs),
        table_paragraph_count=sum(1 for item in value.paragraphs if item.is_in_table),
        story_summaries=story_summaries,
    )
