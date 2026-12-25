"""SDK contract component: meta. Public imports remain sdk.models."""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from typing import Any
from typing import Dict
from typing import Mapping
from typing import Optional
from typing import Tuple

@dataclass(frozen=True)
class SdkManifest:
    """Text-free SDK capability manifest.

    manifest 是宿主执行前的能力协商结果，不是识别计划。它只声明当前 wheel
    支持的协议、坐标编码和绑定范围；不携带正文，也不能被当成 HostSnapshot
    或 RecognitionPlan 使用。
    """

    schema_version: str
    package_version: str
    integration_contract_versions: Tuple[str, ...]
    recognition_plan_versions: Tuple[str, ...]
    host_snapshot_versions: Tuple[str, ...]
    recognition_binding_versions: Tuple[str, ...]
    validation_report_versions: Tuple[str, ...]
    host_snapshot_summary_versions: Tuple[str, ...]
    source_locator_versions: Tuple[str, ...]
    host_text_contract_versions: Tuple[str, ...]
    offset_encodings: Tuple[str, ...]
    capabilities: Tuple[str, ...]
    binding_scope: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "package_version": self.package_version,
            "integration_contract_versions": list(self.integration_contract_versions),
            "recognition_plan_versions": list(self.recognition_plan_versions),
            "host_snapshot_versions": list(self.host_snapshot_versions),
            "recognition_binding_versions": list(self.recognition_binding_versions),
            "validation_report_versions": list(self.validation_report_versions),
            "host_snapshot_summary_versions": list(self.host_snapshot_summary_versions),
            "source_locator_versions": list(self.source_locator_versions),
            "host_text_contract_versions": list(self.host_text_contract_versions),
            "offset_encodings": list(self.offset_encodings),
            "capabilities": list(self.capabilities),
            "binding_scope": dict(self.binding_scope),
        }


@dataclass(frozen=True)
class ValidationIssue:
    """One non-sensitive protocol validation issue."""

    code: str
    path: str
    severity: str
    detail: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "path": self.path or "$",
            "severity": self.severity,
            "detail": dict(self.detail),
        }


@dataclass(frozen=True)
class ValidationReport:
    """Public validation result returned by validate_* helpers.

    所有 Mapping 输入都先转成这个脱敏报告，再决定是否反序列化。错误详情
    使用允许字段白名单，保证 Python API 和宿主侧看到相同稳定错误码，
    但不会泄露正文、绝对路径或 traceback。
    """

    valid: bool
    errors: Tuple[ValidationIssue, ...] = ()
    warnings: Tuple[ValidationIssue, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "valid": self.valid,
            "errors": [issue.to_dict() for issue in self.errors],
            "warnings": [issue.to_dict() for issue in self.warnings],
        }


@dataclass(frozen=True)
class HostStorySummary:
    story_id: str
    story_type: str
    paragraph_count: int
    table_paragraph_count: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "story_id": self.story_id,
            "story_type": self.story_type,
            "paragraph_count": self.paragraph_count,
            "table_paragraph_count": self.table_paragraph_count,
        }


@dataclass(frozen=True)
class HostSnapshotSummary:
    """Text-free snapshot summary for diagnostics only; not bindable.

    宿主可以把 summary 发给日志或远程诊断系统，因为它只含数量、版本和故事
    区域统计。真正绑定必须使用 HostSnapshot 原文快照；把 summary 传入绑定
    入口会被拒绝，避免用不可验证摘要生成可执行 Range。
    """

    summary_type: str
    snapshot_id: str
    integration_contract_version: str
    text_contract_version: str
    offset_encoding: str
    host_type: str
    document_identity: Optional[str]
    document_revision: Optional[str]
    paragraph_count: int
    table_paragraph_count: int
    story_summaries: Tuple[HostStorySummary, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "summary_type": self.summary_type,
            "snapshot_id": self.snapshot_id,
            "integration_contract_version": self.integration_contract_version,
            "text_contract_version": self.text_contract_version,
            "offset_encoding": self.offset_encoding,
            "host": {"kind": self.host_type},
            "document_identity": self.document_identity,
            "document_revision": self.document_revision,
            "paragraph_count": self.paragraph_count,
            "table_paragraph_count": self.table_paragraph_count,
            "story_summaries": [item.to_dict() for item in self.story_summaries],
            "bindable": False,
        }
