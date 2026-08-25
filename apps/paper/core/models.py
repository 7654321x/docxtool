from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any


class BreakAction(str, Enum):
    NONE = "无"
    PAGE_BREAK = "分页符"
    SECTION_NEXT_PAGE = "分节符_下一页"
    SECTION_CONTINUOUS = "分节符_连续"
    SECTION_ODD_PAGE = "分节符_奇数页"
    SECTION_EVEN_PAGE = "分节符_偶数页"


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


@dataclass(frozen=True)
class GlobalSettings:
    page_size: str = "A4"
    orientation: str = "纵向"
    margin_top: str = "3.5cm"
    margin_bottom: str = "2.5cm"
    margin_left: str = "2.8cm"
    margin_right: str = "2.6cm"
    default_line_spacing: str = "1.5"
    default_space_before: str = "0磅"
    default_space_after: str = "0磅"
    western_font: str = "Times New Roman"
    digit_font: str = "Times New Roman"
    formula_font: str = "Cambria Math"
    header_distance: str = "2.5cm"
    footer_distance: str = "2cm"
    page_number_font: str = "Times New Roman"
    page_number_font_size: str = "小五"
    page_number_alignment: str = "居中"
    header_enabled: bool = False
    header_odd_text: str = ""
    header_even_text: str = ""
    header_font: str = "宋体"
    header_font_size: str = "小五"
    header_odd_alignment: str = "右对齐"
    header_even_alignment: str = "左对齐"
    header_first_page: bool = False
    header_even_odd: bool = True
    western_font_exceptions: frozenset[str] = frozenset()
    punctuation_fix_enabled: bool = False
    punctuation_fix_scope_nodes: frozenset[str] = frozenset()
    punctuation_fix_skip_nodes: frozenset[str] = frozenset()


@dataclass(frozen=True)
class FlowRule:
    order: int
    module: str
    start_node: str
    break_action: BreakAction
    page_number_rule: str
    header_rule: str = ""


@dataclass(frozen=True)
class StyleRule:
    module: str
    node: str
    inherit: str | None = None
    description: str | None = None
    text: str | None = None
    properties: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class HeadingRule:
    node: str
    type_id: str
    level: int
    pattern: str
    preserve_numbering: bool = True
    include_in_toc: bool = True
    toc_level: int | None = None
    description: str | None = None


@dataclass(frozen=True)
class FormatConfig:
    name: str
    version: str
    source_path: Path
    global_settings: GlobalSettings
    flow_rules: list[FlowRule]
    style_rules: dict[str, StyleRule]
    heading_rules: list[HeadingRule] = field(default_factory=list)


@dataclass
class ParagraphData:
    id: str
    text: str
    type_id: str
    meta: dict[str, Any] = field(default_factory=dict)
    style: StyleRule | None = None


@dataclass
class DocumentData:
    paragraphs: list[ParagraphData]
    footnotes: dict[int, str] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class LayoutStep:
    module: str
    start_node: str
    break_action: BreakAction
    page_number_rule: str
    header_rule: str = ""


@dataclass(frozen=True)
class LayoutPlan:
    steps: list[LayoutStep]


@dataclass(frozen=True)
class FormatResult:
    input_path: Path
    output_path: Path
    config_path: Path
    paragraph_count: int
    warnings: list[str] = field(default_factory=list)


@dataclass
class TaskRecord:
    task_id: str
    trace_id: str
    doc_id: str
    status: TaskStatus
    task_dir: Path
    input_path: Path
    output_path: Path
    config_path: Path
    log_path: Path
    json_log_path: Path
    upload_file_name: str = ""
    owner_id: str = ""
    client_upload_id: str = ""
    file_size: int = 0
    template_id: int | None = None
    template_name: str = ""
    template_file_name: str = ""
    output_file_id: int | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None
    result: FormatResult | None = None
    recognition_paragraphs: list[dict[str, Any]] | None = None
    recognition_nodes: list[dict[str, Any]] | None = None
    recognition_status: str = "idle"
    recognition_error: str | None = None
