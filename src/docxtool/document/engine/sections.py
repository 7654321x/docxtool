"""渲染阶段分节页面布局与页眉页脚引用保留。

本模块属于 Renderer 内部能力：只处理输出 DOCX 的 sectPr、页边距、
文档网格和页眉页脚关系，不读取识别状态，也不修改段落类型。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
import math

from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.enum.text import WD_LINE_SPACING
from docx.shared import Pt

from docxtool.document.configuration.models import PageSettings
from docxtool.document.engine.paragraph_styles import (
    STYLE_PROFILE_WPS_BUILTIN,
    STYLE_PROFILE_WPS_DOCXTOOL,
    normalize_style_profile,
)
from docxtool.document.diagnostics.logging import logger
from docxtool.document.errors import ExportError
from docxtool.document.engine.style_catalog import _line_spacing_twips
from docxtool.document.engine.typography import fit_mixed_runs_to_grid


OFFICIAL_GRID_FONT_SIZE_PT = 16.0

# Preserve the stored labels (including the historic 网络 spelling).
_GRID_TYPES = {
    "文字对齐字符网络": "linesAndChars", "文字对齐字符网格": "linesAndChars",
    "指定行和字符网格": "linesAndChars", "只指定行网格": "lines",
    "只指定字符网格": "snapToChars", "无网格": "default", "无": "default",
}


@dataclass
class NativePageSettings(PageSettings):
    """The native Writer's character pitch is relative to its final Normal size."""

    grid_type: str = "linesAndChars"
    grid_font_size_pt: float = OFFICIAL_GRID_FONT_SIZE_PT
    preserve_section_layout: bool = False
    format_story_distances: bool = False

    @classmethod
    def from_profile(cls, settings, rules):
        grid_type = _GRID_TYPES.get(settings.grid_alignment)
        if grid_type is None:
            raise ValueError("WPS_FORMAT_CONFIG_FAILED")
        size = rules[5].font_size_pt if len(rules) > 5 else OFFICIAL_GRID_FONT_SIZE_PT
        return cls(**vars(settings), grid_type=grid_type, grid_font_size_pt=round(size * 2) / 2)


def sectPr_with_preserved_header_footer_refs(sectPr, doc_part, source_parts, part_copier):
    """复制分节属性并迁移页眉页脚关系。

    传入源 sectPr、目标 doc part、源 rId 到 Part 的映射和关系复制器；
    返回复制后的 sectPr。若源为空返回 None。
    """
    if sectPr is None:
        return None

    copied_sectPr = copy.deepcopy(sectPr)
    if not source_parts:
        return copied_sectPr
    if part_copier is None:
        raise ExportError("缺少节页眉/页脚关系复制器，无法保留引用")

    for tag, reltype in (
        (qn("w:headerReference"), RT.HEADER),
        (qn("w:footerReference"), RT.FOOTER),
    ):
        for ref in list(copied_sectPr.findall(tag)):
            old_rid = ref.get(qn("r:id"))
            source_part = source_parts.get(old_rid)
            if source_part is None:
                raise ExportError(f"无法解析节页眉/页脚引用: {old_rid}")
            new_part = part_copier.copy_part(source_part)
            ref.set(qn("r:id"), doc_part.relate_to(new_part, reltype))

    return copied_sectPr


def sectPr_is_landscape(sectPr) -> bool:
    """判断分节是否为横向页面。

    传入 sectPr XML；返回 bool。优先使用 orient，缺失时按页宽页高判断。
    """
    pg_sz = sectPr.find(qn("w:pgSz")) if sectPr is not None else None
    if pg_sz is None:
        return False
    if pg_sz.get(qn("w:orient")) == "landscape":
        return True
    raw_width = pg_sz.get(qn("w:w"))
    raw_height = pg_sz.get(qn("w:h"))
    if raw_width is None and raw_height is None:
        return False
    if raw_width is None or raw_height is None:
        raise ValueError("DOCX_SECTION_PAGE_SIZE_INCOMPLETE")
    try:
        width = int(raw_width)
        height = int(raw_height)
    except (TypeError, ValueError) as exc:
        raise ValueError("DOCX_SECTION_PAGE_SIZE_INVALID") from exc
    if width <= 0 or height <= 0:
        raise ValueError("DOCX_SECTION_PAGE_SIZE_INVALID")
    return width > height


def section_margins_cm(settings: PageSettings, is_landscape: bool) -> tuple[float, float, float, float]:
    """计算分节页边距。

    传入页面设置和是否横向；返回 top、bottom、left、right 的厘米值。
    横向分节按物理边旋转纵向配置。
    """
    if not is_landscape:
        return (
            settings.margin_top_cm,
            settings.margin_bottom_cm,
            settings.margin_left_cm,
            settings.margin_right_cm,
        )
    return (
        settings.margin_left_cm,
        settings.margin_right_cm,
        settings.margin_bottom_cm,
        settings.margin_top_cm,
    )


def line_spacing_twips(settings: PageSettings) -> int:
    """把配置行距转换为 Word twips。

    传入 PageSettings；返回整数 twips。非法或空值按 28 磅处理。
    """
    try:
        value = float(settings.line_spacing_value)
    except (TypeError, ValueError):
        value = 28.0
    if value <= 0:
        value = 28.0
    return int(round(value * 20))


def doc_grid_char_space(
    content_width_twips: float,
    chars_per_line: int,
    font_size_pt: float,
) -> int:
    """计算 OOXML docGrid 字距。

    传入版心宽度 twips、每行字数和网格基准字号；返回 Word 要求的
    charSpace 整数值，即“目标字距与字号差值（磅）×4096”。
    """
    desired_pitch_pt = content_width_twips / chars_per_line / 20
    return math.floor((desired_pitch_pt - font_size_pt) * 4096)


def _set_normal_style_font_size(document, font_size_pt: float) -> None:
    """Set only Normal's explicit Western and complex-script font size."""
    normal = document.styles["Normal"]
    run_properties = normal.element.get_or_add_rPr()
    half_points = str(int(round(font_size_pt * 2)))
    for tag in ("w:sz", "w:szCs"):
        elements = run_properties.findall(qn(tag))
        element = elements[0] if elements else OxmlElement(tag)
        element.set(qn("w:val"), half_points)
        if not elements:
            run_properties.append(element)
        for duplicate in elements[1:]:
            run_properties.remove(duplicate)


def _matches_retained_grid(section, grid, settings, baseline):
    """Use retained geometry only when it proves the requested character pitch."""
    if (not isinstance(settings, NativePageSettings) or settings.chars_per_line <= 0
            or grid.get(qn("w:type")) != settings.grid_type
            or any(len(section.findall(qn("w:" + tag))) != 1 for tag in ("docGrid", "pgSz", "pgMar"))):
        return False
    size, margins = section.find(qn("w:pgSz")), section.find(qn("w:pgMar"))
    try:
        width = int(size.get(qn("w:w")))
        left, right = (int(margins.get(qn("w:" + name))) for name in ("left", "right"))
        count = int(grid.get(qn("w:charsPerLine"), settings.chars_per_line))
        return (min(left, right) >= 0 and width > left + right and count == settings.chars_per_line
                and int(margins.get(qn("w:gutter"), "0")) == 0
                and int(grid.get(qn("w:charSpace"))) == doc_grid_char_space(width - left - right, count, baseline))
    except (TypeError, ValueError, OverflowError):
        return False


def fit_mixed_body_paragraphs_to_grid(document, paragraph_elements: set, *, settings=None, retained=False) -> None:
    """Apply run advance correction using each paragraph's final section grid.

    A paragraph sectPr ends (rather than begins) its section. Walk backwards
    after all section copying so landscape and retained source sections use
    their own canonical charSpace, without recalculating the page geometry.
    """
    if not paragraph_elements:
        return
    baseline = _grid_baseline(settings)
    section = document._element.body.sectPr
    for paragraph in reversed(document.paragraphs):
        properties = paragraph._p.pPr
        if properties is not None and properties.sectPr is not None:
            section = properties.sectPr
        if paragraph._p not in paragraph_elements or section is None:
            continue
        grid = section.find(qn("w:docGrid"))
        if grid is None or grid.get(qn("w:type")) not in ("linesAndChars", "snapToChars"):
            continue
        char_space = grid.get(qn("w:charSpace"))
        if char_space is None or (retained and not _matches_retained_grid(section, grid, settings, baseline)):
            continue
        pitch_pt = baseline + int(char_space) / 4096
        fit_mixed_runs_to_grid(paragraph, pitch_pt, baseline)


def _grid_baseline(settings):
    # charSpace is a delta from the document's Normal style, not a pitch.
    return settings.grid_font_size_pt if isinstance(settings, NativePageSettings) else OFFICIAL_GRID_FONT_SIZE_PT


def _append_doc_grid(sectPr, settings, content_width):
    native = isinstance(settings, NativePageSettings)
    kind = settings.grid_type if native else _GRID_TYPES.get(settings.grid_alignment, "linesAndChars")
    baseline = _grid_baseline(settings)
    doc_grid = OxmlElement("w:docGrid")
    doc_grid.set(qn("w:type"), kind)
    if kind in ("linesAndChars", "snapToChars"):
        char_space = doc_grid_char_space(
            round(content_width) if native else content_width, settings.chars_per_line, baseline,
        )
        doc_grid.set(qn("w:charsPerLine"), str(settings.chars_per_line))
        doc_grid.set(qn("w:charSpace"), str(char_space))
    if kind != "default":
        doc_grid.set(qn("w:linesPerPage"), str(settings.lines_per_page))
        doc_grid.set(qn("w:linePitch"), str(line_spacing_twips(settings)))
    sectPr.append(doc_grid)
    logger.debug(
        "[网格] 类型=%s 基准字号=%spt 版心=%stwip charSpace=%s linePitch=%s",
        kind, baseline, content_width, doc_grid.get(qn("w:charSpace")), doc_grid.get(qn("w:linePitch")),
    )


def set_story_distances(pg_mar, settings):
    """Shared Web/native serialization of the two profile-owned story offsets."""
    pg_mar.set(qn("w:header"), str(int(round(settings.header_top_cm * 567))))
    pg_mar.set(qn("w:footer"), str(int(round(settings.footer_bottom_cm * 567))))


def set_sectPr_page_layout(
    sectPr,
    settings: PageSettings,
    doc_mode: str = "",
) -> None:
    """写入单个分节的页面尺寸、页边距和文档网格。

    传入 sectPr、页面设置和文档模式；返回 None，直接修改 sectPr XML。
    SCHEME 模式不写 docGrid。
    """
    if sectPr is None:
        return

    pg_sz = sectPr.find(qn("w:pgSz"))
    is_landscape = sectPr_is_landscape(sectPr)
    if not is_landscape:
        if pg_sz is None:
            pg_sz = OxmlElement("w:pgSz")
            sectPr.insert(0, pg_sz)
        pg_sz.set(qn("w:w"), str(int(round(settings.page_width_cm * 567))))
        pg_sz.set(qn("w:h"), str(int(round(settings.page_height_cm * 567))))
        pg_sz.attrib.pop(qn("w:orient"), None)
    elif pg_sz is not None:
        pg_sz.set(qn("w:orient"), "landscape")

    margin_top, margin_bottom, margin_left, margin_right = section_margins_cm(
        settings, is_landscape
    )

    pg_mar = sectPr.find(qn("w:pgMar"))
    if pg_mar is None:
        pg_mar = OxmlElement("w:pgMar")
        sectPr.append(pg_mar)
    top_twips = int(round(margin_top * 567))
    bottom_twips = int(round(margin_bottom * 567))
    left_twips = int(round(margin_left * 567))
    right_twips = int(round(margin_right * 567))
    pg_mar.set(qn("w:top"), str(top_twips))
    pg_mar.set(qn("w:bottom"), str(bottom_twips))
    pg_mar.set(qn("w:left"), str(left_twips))
    pg_mar.set(qn("w:right"), str(right_twips))
    set_story_distances(pg_mar, settings)

    for old in sectPr.findall(qn("w:docGrid")):
        sectPr.remove(old)
    if settings.chars_per_line > 0 and settings.lines_per_page > 0 and doc_mode != "SCHEME":
        page_w = (29.7 if is_landscape else settings.page_width_cm) * 567
        if is_landscape and pg_sz is not None:
            raw_page_width = pg_sz.get(qn("w:w"))
            if raw_page_width is not None:
                try:
                    parsed_page_width = int(raw_page_width)
                except (TypeError, ValueError) as exc:
                    raise ValueError("DOCX_SECTION_PAGE_WIDTH_INVALID") from exc
                if parsed_page_width <= 0:
                    raise ValueError("DOCX_SECTION_PAGE_WIDTH_INVALID")
                page_w = parsed_page_width
        content_width = (
            page_w
            - int(pg_mar.get(qn("w:left")))
            - int(pg_mar.get(qn("w:right")))
        )
        _append_doc_grid(sectPr, settings, content_width)


def write_doc_grid(section, settings: PageSettings, doc_mode: str = "") -> bool:
    """向单个 section 写入文档网格。

    传入 python-docx section、页面设置和文档模式；返回 bool 表示是否写入。
    每行字数或每页行数为 0，或 SCHEME 模式时跳过。
    """
    if settings.chars_per_line <= 0 or settings.lines_per_page <= 0:
        return False
    if doc_mode == "SCHEME":
        return False
    sectPr = section._sectPr
    for old in sectPr.findall(qn("w:docGrid")):
        sectPr.remove(old)

    pg_sz = sectPr.find(qn("w:pgSz"))
    pg_mar = sectPr.find(qn("w:pgMar"))
    try:
        page_w = int(pg_sz.get(qn("w:w")))
        left = int(pg_mar.get(qn("w:left")))
        right = int(pg_mar.get(qn("w:right")))
    except (AttributeError, TypeError, ValueError):
        twips_per_cm = 1440 / 2.54
        page_w = round(settings.page_width_cm * twips_per_cm)
        left = round(settings.margin_left_cm * twips_per_cm)
        right = round(settings.margin_right_cm * twips_per_cm)
    _append_doc_grid(sectPr, settings, page_w - left - right)
    return True


def apply_page_settings(
    doc,
    settings: PageSettings,
    doc_mode: str = "",
    *,
    style_profile: str = "docxtool",
) -> None:
    """设置输出文档全局页面、字体默认值和兼容网格。

    传入目标 Document、页面设置和文档模式；返回 None，直接写入
    documentDefaults、Normal 样式、各节 sectPr 和 settings 兼容项。
    """
    resolved_style_profile = normalize_style_profile(style_profile)
    preserve_builtin_styles = resolved_style_profile in {
        STYLE_PROFILE_WPS_BUILTIN,
        STYLE_PROFILE_WPS_DOCXTOOL,
    }
    styles_element = doc.styles._element
    docDefaults = styles_element.find(qn("w:docDefaults"))
    if docDefaults is None:
        docDefaults = OxmlElement("w:docDefaults")
        styles_element.insert(0, docDefaults)

    if not preserve_builtin_styles:
        rPrDefault = docDefaults.find(qn("w:rPrDefault"))
        if rPrDefault is None:
            rPrDefault = OxmlElement("w:rPrDefault")
            docDefaults.append(rPrDefault)
        rPrDef = rPrDefault.find(qn("w:rPr"))
        if rPrDef is None:
            rPrDef = OxmlElement("w:rPr")
            rPrDefault.append(rPrDef)
        for old in rPrDef.findall(qn("w:rFonts")):
            rPrDef.remove(old)
        for old in rPrDef.findall(qn("w:sz")):
            rPrDef.remove(old)
        for old in rPrDef.findall(qn("w:szCs")):
            rPrDef.remove(old)
        # Change the requested East Asian default only. Other slots or an absent explicit
        # override are user data; do not inject English/Arabic into an unrelated profile.
        if settings.east_asia_language != "preserve":
            lang = rPrDef.find(qn("w:lang"))
            if lang is None:
                lang = OxmlElement("w:lang")
                rPrDef.append(lang)
            lang.set(qn("w:eastAsia"), settings.east_asia_language)
        df = OxmlElement("w:rFonts")
        df.set(qn("w:eastAsia"), "仿宋_GB2312")
        df.set(qn("w:ascii"), "仿宋_GB2312")
        df.set(qn("w:hAnsi"), "仿宋_GB2312")
        df.set(qn("w:hint"), "eastAsia")
        rPrDef.append(df)
        sz = OxmlElement("w:sz")
        sz.set(qn("w:val"), "32")
        rPrDef.append(sz)
        szCs = OxmlElement("w:szCs")
        szCs.set(qn("w:val"), "32")
        rPrDef.append(szCs)

    # python-docx 自带模板的 pPrDefault 带 w:after="200"（段后 10 磅）和 1.15 倍行距。
    # 透传表格单元格绑定的 DCT-Preserved-* 源默认样式没有 basedOn 也不带 w:spacing，
    # 会直接落到这里，因此默认值层必须与 Normal / DCT-* 对齐。
    pPrDefault = docDefaults.find(qn("w:pPrDefault"))
    if pPrDefault is None:
        pPrDefault = OxmlElement("w:pPrDefault")
        docDefaults.append(pPrDefault)
    pPrDef = pPrDefault.find(qn("w:pPr"))
    if pPrDef is None:
        pPrDef = OxmlElement("w:pPr")
        pPrDefault.append(pPrDef)
    for old in pPrDef.findall(qn("w:spacing")):
        pPrDef.remove(old)
    default_spacing = OxmlElement("w:spacing")
    default_spacing.set(qn("w:before"), "0")
    default_spacing.set(qn("w:after"), "0")
    default_spacing.set(qn("w:line"), str(_line_spacing_twips(settings)))
    default_spacing.set(qn("w:lineRule"), "exact")
    pPrDef.append(default_spacing)

    style = None
    if not preserve_builtin_styles:
        style = doc.styles["Normal"]
        style.font.size = Pt(16)
        style.font.name = "仿宋_GB2312"
        rPr = style.element.get_or_add_rPr()
        for old in rPr.findall(qn("w:rFonts")):
            rPr.remove(old)
        rFonts = OxmlElement("w:rFonts")
        rFonts.set(qn("w:eastAsia"), "仿宋_GB2312")
        rFonts.set(qn("w:ascii"), "仿宋_GB2312")
        rFonts.set(qn("w:hAnsi"), "仿宋_GB2312")
        rFonts.set(qn("w:hint"), "eastAsia")
        rPr.insert(0, rFonts)

    official_grid_enabled = (
        settings.chars_per_line > 0
        and settings.lines_per_page > 0
        and doc_mode != "SCHEME"
    )
    if (
        resolved_style_profile == STYLE_PROFILE_WPS_DOCXTOOL
        and official_grid_enabled
    ):
        _set_normal_style_font_size(doc, OFFICIAL_GRID_FONT_SIZE_PT)

    for section in doc.sections:
        set_sectPr_page_layout(section._sectPr, settings, doc_mode)

    logger.debug(
        "[页面] 边距 上%s 下%s 左%s 右%s cm",
        settings.margin_top_cm,
        settings.margin_bottom_cm,
        settings.margin_left_cm,
        settings.margin_right_cm,
    )

    settings_element = doc.settings._element
    compat = settings_element.find(qn("w:compat"))
    if compat is None:
        compat = OxmlElement("w:compat")
        settings_element.append(compat)
    for name, val in [
        ("compatibilityMode", "15"),
        ("overrideTableStyleFontSizeAndJustification", "1"),
        ("noExtraLineSpacing", "1"),
        ("useFELayout", "1"),
        ("balanceSingleByteDoubleByteWidth", "1"),
        ("doNotExpand", "1"),
        ("doNotLeaveBackslashAlone", "1"),
    ]:
        el = OxmlElement("w:compatSetting")
        el.set(qn("w:name"), name)
        el.set(qn("w:val"), val)
        compat.append(el)

    if style is not None:
        style.paragraph_format.space_before = Pt(0)
        style.paragraph_format.space_after = Pt(0)
        style.paragraph_format.line_spacing = Pt(settings.line_spacing_value)
        style.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        style_pPr = style.element.get_or_add_pPr()
        for old in style_pPr.findall(qn("w:contextualSpacing")):
            style_pPr.remove(old)
        ctxSpc = OxmlElement("w:contextualSpacing")
        ctxSpc.set(qn("w:val"), "0")
        style_pPr.append(ctxSpc)


def copy_paragraph_sectPr(para, sectPr, source_parts=None, part_copier=None,
                          settings: PageSettings | None = None, doc_mode: str = "") -> None:
    """把源分节属性复制到段落上。

    传入目标段落、源 sectPr、可选页眉页脚关系映射、关系复制器和页面设置；
    返回 None，直接替换段落 pPr 下的 sectPr。
    """
    if sectPr is None:
        return
    pPr = para._element.get_or_add_pPr()
    old = pPr.find(qn("w:sectPr"))
    if old is not None:
        pPr.remove(old)
    copied = sectPr_with_preserved_header_footer_refs(
        sectPr,
        para.part,
        source_parts or {},
        part_copier,
    )
    if settings is not None:
        set_sectPr_page_layout(copied, settings, doc_mode)
    pPr.append(copied)


def replace_body_sectPr(doc, sectPr, source_parts=None, part_copier=None,
                        settings: PageSettings | None = None, doc_mode: str = "") -> None:
    """替换文档 body 末尾分节属性。

    传入目标 Document、源 sectPr、可选页眉页脚关系映射、关系复制器和页面设置；
    返回 None，直接替换 body 下的 sectPr。
    """
    if sectPr is None:
        return
    body = doc._body._element
    old = body.find(qn("w:sectPr"))
    if old is not None:
        body.remove(old)
    copied = sectPr_with_preserved_header_footer_refs(
        sectPr,
        doc.part,
        source_parts or {},
        part_copier,
    )
    if settings is not None:
        set_sectPr_page_layout(copied, settings, doc_mode)
    body.append(copied)


def has_imported_header_footer_refs(doc_data) -> bool:
    """判断导入数据是否带有页眉页脚关系。

    传入 DocumentData 或兼容对象；返回 bool。只读取
    section_relationship_parts 属性，不触碰段落识别结果。
    """
    return bool(getattr(doc_data, "section_relationship_parts", None))


def preserve_even_and_odd_headers_setting(doc, doc_data) -> None:
    """保留源文档奇偶页不同设置。

    传入目标 Document 和 DocumentData；返回 None。若源数据带有
    even_and_odd_headers，则复制到目标 settings XML。
    """
    setting = getattr(doc_data, "even_and_odd_headers", None)
    if setting is None:
        return

    settings_element = doc.settings._element
    old = settings_element.find(qn("w:evenAndOddHeaders"))
    if old is not None:
        settings_element.remove(old)
    settings_element.append(copy.deepcopy(setting))
