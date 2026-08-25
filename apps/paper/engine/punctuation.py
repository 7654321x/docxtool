from __future__ import annotations

import re

from ..core.models import DocumentData, FormatConfig, ParagraphData
from ..infra.logging_utils import bind_log_context, log_event
from .formatter import TYPE_TO_NODE


_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_PROTECTED_RE = re.compile(
    r"(?P<url>https?://[^\s，。；：！？（）《》]+)"
    r"|(?P<email>[\w.+-]+@[\w.-]+\.[A-Za-z]{2,})"
    r"|(?P<doi>\b10\.\d{4,9}/[^\s，。；：！？（）《》]+)"
    r"|(?P<path>[A-Za-z]:\\[^\s，。；：！？]+)"
)

_DEFAULT_SCOPE_NODES = frozenset(
    {
        "正文_段落",
        "一级标题",
        "二级标题",
        "三级标题",
        "四级标题",
        "中文摘要_标题",
        "中文摘要_正文",
        "中文摘要_关键词",
        "目录_总标题",
        "目录_一级标题",
        "目录_二级标题",
        "目录_三级标题",
        "结论_标题",
        "结论_正文",
        "参考文献_标题",
        "参考文献_条目",
        "致谢_标题",
        "致谢_正文",
        "附录_标题",
        "附录_内容",
        "脚注",
    }
)
_DEFAULT_SKIP_NODES = frozenset(
    {
        "英文摘要_标题",
        "英文摘要_正文",
        "英文摘要_关键词",
        "公式",
        "图片_标题",
        "图片_图注",
        "表格_标题",
        "表格_表注",
    }
)


def apply_punctuation_fix(doc: DocumentData, config: FormatConfig) -> DocumentData:
    settings = config.global_settings
    if not settings.punctuation_fix_enabled:
        return doc

    scope = settings.punctuation_fix_scope_nodes or _DEFAULT_SCOPE_NODES
    skip = settings.punctuation_fix_skip_nodes or _DEFAULT_SKIP_NODES
    with bind_log_context(stage="punctuation", engine="FormatEngine", module="PunctuationFixer"):
        for paragraph in doc.paragraphs:
            if not _should_fix_paragraph(paragraph, scope, skip):
                continue
            before = paragraph.text
            after = normalize_chinese_punctuation(before)
            if before != after:
                paragraph.text = after
                log_event(
                    "punctuation.paragraph",
                    paragraph_id=paragraph.id,
                    paragraph_type=paragraph.type_id,
                    rule_id="FORMAT_PUNCTUATION_CHINESE",
                    reason="normalize half-width punctuation in Chinese paragraph nodes",
                    before={"text": before},
                    after={"text": after},
                    result="OK",
                )

        for footnote_id, text in list(doc.footnotes.items()):
            before = text
            after = normalize_chinese_punctuation(text)
            if before != after:
                doc.footnotes[footnote_id] = after
                log_event(
                    "punctuation.footnote",
                    footnote_id=footnote_id,
                    rule_id="FORMAT_PUNCTUATION_CHINESE_FOOTNOTE",
                    reason="normalize half-width punctuation in Chinese footnote text",
                    before={"text": before},
                    after={"text": after},
                    result="OK",
                )
    return doc


def normalize_chinese_punctuation(text: str) -> str:
    if not text or not _CJK_RE.search(text):
        return text

    protected: list[str] = []

    def stash(match: re.Match[str]) -> str:
        original = match.group(0)
        suffix = ""
        if original.endswith("."):
            original = original[:-1]
            suffix = "."
        protected.append(original)
        return f"\uE000{len(protected) - 1}\uE001{suffix}"

    value = _PROTECTED_RE.sub(stash, text)
    value = value.replace("...", "……")
    value = re.sub(r"(?<!-)---?(?!-)", "——", value)
    value = _normalize_double_quotes(value)
    value = _normalize_angle_brackets(value)
    value = value.translate(
        str.maketrans(
            {
                ",": "，",
                ";": "；",
                ":": "：",
                "?": "？",
                "!": "！",
                "(": "（",
                ")": "）",
            }
        )
    )
    value = re.sub(r"(?<!\d)\.(?!\d)", "。", value)

    for index, original in enumerate(protected):
        value = value.replace(f"\uE000{index}\uE001", original)
    return value


def _should_fix_paragraph(paragraph: ParagraphData, scope: frozenset[str], skip: frozenset[str]) -> bool:
    if paragraph.type_id == "passthrough" or paragraph.meta.get("render_passthrough"):
        return False
    node = paragraph.style.node if paragraph.style else TYPE_TO_NODE.get(paragraph.type_id, paragraph.type_id)
    if node in skip or paragraph.type_id in skip:
        return False
    if node in scope or paragraph.type_id in scope:
        return True
    return bool(_CJK_RE.search(paragraph.text)) and paragraph.type_id not in {"english_abstract", "english_abstract_body", "english_abstract_key", "equation"}


def _normalize_double_quotes(text: str) -> str:
    result: list[str] = []
    opening = True
    for char in text:
        if char == '"':
            result.append("“" if opening else "”")
            opening = not opening
        else:
            result.append(char)
    return "".join(result)


def _normalize_angle_brackets(text: str) -> str:
    return re.sub(
        r"<([^<>]*[\u4e00-\u9fff][^<>]*)>",
        lambda match: f"《{match.group(1)}》",
        text,
    )
