"""engine_normal — 通用公文排版样式重写。"""

import copy

from docxtool.document.text.special_bold import iter_special_bold_leads


def _copy(rule):
    return copy.copy(rule)


def key_value_follows_body(pd, rule, style_profile):
    """Use the shared body rule when the profile opts out of the legacy A:B layout."""
    return (
        rule.key_value_follow_body
        and (pd.type_id in {"key_value_line", "responsibility_line"}
             or (pd.type_id == "body" and bool(pd.meta.get("colon_bold"))))
    )


def resolve(pd, raw_rule, rules, meta=None, *, style_profile="docxtool"):
    """通用模式样式重写。"""
    meta = meta or pd.meta or {}
    r = raw_rule
    if key_value_follows_body(pd, r, style_profile):
        return _copy(r)

    # These roles have their own row, even when an older style or
    # recognition hint says no_indent. Default recipient values are zero.
    if pd.type_id in {
        "addressing", "title2", "closing", "glossary_item", "glossary_title",
    }:
        return _copy(r)

    # Resolve structural alignment and indentation *before* writing pPr.
    # Previously paragraph_renderer applied these as a second XML mutation.
    if pd.type_id == "dispatch_number":
        r = _copy(r)
        r.alignment = "居中"
        r.first_line_indent = 0.0
        return r

    if meta.get("is_title"):
        return _copy(r)
    if pd.type_id == "title_cont":
        return _copy(r)
    if pd.type_id == "date_line":
        r = _copy(r)
        r.date_line_compress = True
        return r
    if pd.type_id == "author_line":
        return _copy(r)
    if pd.type_id in {"meeting_title_meta", "location_line"}:
        return _copy(r)
    if pd.type_id == "role_name":
        return _copy(r)
    if pd.type_id == "attachment_page_mark":
        return _copy(r)
    if pd.type_id == "attachment_title":
        return _copy(r)
    if pd.type_id in {"responsibility_line", "key_value_line"}:
        r = _copy(r)
        r.alignment = "左对齐"
        r.first_line_indent = 0.0
        return r
    if pd.type_id in ("sign_org", "sign_date"):
        return _copy(r)
    if (meta.get("numbered_bold") and not meta.get("inline_lead_bold")
            and any(iter_special_bold_leads(pd.text))):
        r = _copy(r)
        r.bold = True
        return r
    if meta.get("no_indent"):
        r = _copy(r)
        r.first_line_indent = 0.0
        return r
    if pd.type_id == "sign_off":
        return _copy(r)
    if meta.get("align_right"):
        r = _copy(r)
        r.alignment = "右对齐"
        return r
    return r
