"""Paper formatting settings shared by sparse overlays and complete profiles.

The shipped template owns recognition and flow. A sparse overlay may set only
published scalars; a full profile must preserve the immutable template contract.
Both validate the same known fields and use the same engine parser.
"""

from __future__ import annotations

from copy import deepcopy
import math
import re
from typing import TYPE_CHECKING

from .core.models import FormatConfig
from .engine.config_loader import load_template_config_from_mapping
from .errors import PaperError, PaperProfileError
from .templates import template_details, template_mapping

if TYPE_CHECKING:
    from .profile_store import PaperProfileStore


# A custom profile is a formatting overlay on one shipped template.  These
# names are intentionally finite: flow/recognition/pagination contracts stay
# owned by the system template and cannot be introduced by a client payload.
EDITABLE_GLOBAL_SETTINGS = frozenset(
    {
        "page_size",
        "orientation",
        "margin_top",
        "margin_bottom",
        "margin_left",
        "margin_right",
        "western_font",
        "digit_font",
        "formula_font",
        "header_distance",
        "footer_distance",
        "page_number_font",
        "page_number_font_size",
        "page_number_alignment",
    }
)
EDITABLE_HEADER_SETTINGS = frozenset(
    {
        "enabled",
        "odd_text",
        "even_text",
        "font",
        "font_size",
        "odd_alignment",
        "even_alignment",
        "first_page",
        "even_odd",
    }
)
EDITABLE_STYLE_PROPERTIES = frozenset(
    {
        "font",
        "font_size",
        "bold",
        "alignment",
        "first_line_indent",
        "left_indent",
        "line_spacing",
        "space_before",
        "space_after",
        "blank_before",
        "blank_after",
        "numbering_format",
        "numbering_type",
        "outline_level",
        "leader",
    }
)
EDITABLE_STYLE_EXTRA = frozenset({"hanging_indent"})
_STYLE_FIELDS = {
    "properties": EDITABLE_STYLE_PROPERTIES,
    "extra": EDITABLE_STYLE_EXTRA,
}
_VALID_ALIGNMENTS = frozenset({"左对齐", "右对齐", "居中", "两端对齐"})
_VALID_ORIENTATIONS = frozenset({"纵向", "横向"})
_VALID_NUMBERING_TYPES = frozenset({"中文", "阿拉伯"})
_VALID_LEADERS = frozenset({"点线", "空格"})
_VALID_FONT_SIZES = frozenset(
    {
        "初号",
        "小初",
        "一号",
        "小一",
        "二号",
        "小二",
        "三号",
        "小三",
        "四号",
        "小四",
        "五号",
        "小五",
        "六号",
        "小六",
        "七号",
        "八号",
    }
)
_NUMBER_RE = re.compile(r"^-?(?:\d+\.?\d*|\.\d+)$")
_PHYSICAL_LENGTH_RE = re.compile(
    r"^-?(?:\d+\.?\d*|\.\d+)\s*(?:磅|pt|point|cm|厘米|公分)$",
    re.IGNORECASE,
)
_PARAGRAPH_INDENT_RE = re.compile(
    r"^-?(?:\d+\.?\d*|\.\d+)\s*(?:字符|字元|char(?:acter)?|磅|pt|point|cm|厘米|公分)$",
    re.IGNORECASE,
)
_PARAGRAPH_SPACING_RE = re.compile(
    r"^-?(?:\d+\.?\d*|\.\d+)\s*(?:行|line|磅|pt|point)$",
    re.IGNORECASE,
)
_BLANK_SPACING_RE = re.compile(
    r"^-?(?:\d+\.?\d*|\.\d+)\s*(?:cm|厘米|公分|行|line)$",
    re.IGNORECASE,
)
_LINE_SPACING_RE = re.compile(
    r"^-?(?:\d+\.?\d*|\.\d+)\s*(?:倍|行|line|磅|pt|point)$",
    re.IGNORECASE,
)


def _finite_number(value: object, *, minimum: float = 0.0, maximum: float = 100.0) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        amount = float(value)
    elif isinstance(value, str) and _NUMBER_RE.fullmatch(value.strip()):
        amount = float(value.strip())
    else:
        return False
    return math.isfinite(amount) and minimum <= amount <= maximum


def _valid_unit_length(
    value: object,
    pattern: re.Pattern[str],
    *,
    minimum: float = 0.0,
    maximum: float = 100.0,
) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        amount = float(value)
        return math.isfinite(amount) and minimum <= amount <= maximum
    if not isinstance(value, str):
        return False
    text = value.strip()
    if not pattern.fullmatch(text):
        return False
    amount_match = re.match(r"^-?(?:\d+\.?\d*|\.\d+)", text)
    assert amount_match is not None
    amount = float(amount_match.group(0))
    return math.isfinite(amount) and minimum <= amount <= maximum


def _valid_physical_length(value: object, *, minimum: float = 0.0, maximum: float = 100.0) -> bool:
    return isinstance(value, str) and _valid_unit_length(
        value, _PHYSICAL_LENGTH_RE, minimum=minimum, maximum=maximum
    )


def _valid_paragraph_indent(value: object) -> bool:
    return _valid_unit_length(value, _PARAGRAPH_INDENT_RE)


def _valid_paragraph_spacing(value: object) -> bool:
    return _valid_unit_length(value, _PARAGRAPH_SPACING_RE)


def _valid_blank_spacing(value: object) -> bool:
    return _valid_unit_length(value, _BLANK_SPACING_RE)


def validate_editable_value(key: str, value: object) -> None:
    valid = False
    if key == "page_size":
        valid = value == "A4"
    elif key == "orientation":
        valid = isinstance(value, str) and value in _VALID_ORIENTATIONS
    elif key in {"alignment", "page_number_alignment", "odd_alignment", "even_alignment"}:
        valid = isinstance(value, str) and value in _VALID_ALIGNMENTS
    elif key in {"font", "western_font", "digit_font", "formula_font", "page_number_font"}:
        valid = isinstance(value, str) and bool(value.strip()) and len(value.strip()) <= 120
    elif key == "font_size" or key in {"page_number_font_size", "header_font_size"}:
        valid = (isinstance(value, str) and value in _VALID_FONT_SIZES) or _finite_number(value, minimum=1.0, maximum=100.0) or (
            isinstance(value, str)
            and _PHYSICAL_LENGTH_RE.fullmatch(value.strip()) is not None
            and _valid_physical_length(value, minimum=1.0, maximum=100.0)
        )
    elif key == "line_spacing":
        valid = _finite_number(value, minimum=0.1, maximum=100.0)
        if not valid and isinstance(value, str):
            match = _LINE_SPACING_RE.fullmatch(value.strip())
            if match is not None:
                amount = float(re.match(r"^-?(?:\d+\.?\d*|\.\d+)", value.strip()).group(0))
                valid = math.isfinite(amount) and 0.1 <= amount <= 100.0
    elif key in {
        "margin_top",
        "margin_bottom",
        "margin_left",
        "margin_right",
        "header_distance",
        "footer_distance",
    }:
        valid = _valid_physical_length(value)
    elif key in {
        "first_line_indent",
        "left_indent",
        "hanging_indent",
    }:
        valid = _valid_paragraph_indent(value)
    elif key in {
        "space_before",
        "space_after",
    }:
        valid = _valid_paragraph_spacing(value)
    elif key in {
        "blank_before",
        "blank_after",
    }:
        valid = _valid_blank_spacing(value)
    elif key == "outline_level":
        valid = value is None or (
            isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 9
        )
    elif key == "bold" or key in {"enabled", "first_page", "even_odd"}:
        valid = isinstance(value, bool)
    elif key == "numbering_type":
        valid = isinstance(value, str) and value in _VALID_NUMBERING_TYPES
    elif key == "leader":
        valid = isinstance(value, str) and value in _VALID_LEADERS
    elif key == "numbering_format":
        valid = isinstance(value, str) and len(value) <= 80
    elif key in {"odd_text", "even_text"}:
        valid = isinstance(value, str) and len(value) <= 200
    if not valid:
        raise invalid_profile_config()


def invalid_profile_config() -> PaperProfileError:
    """Return one stable error for malformed or immutable config changes."""

    return PaperProfileError("PAPER_PROFILE_CONFIG_INVALID")


def _assert_same_keys(value: object, baseline: object) -> None:
    if not isinstance(value, dict) or not isinstance(baseline, dict):
        raise invalid_profile_config()
    if set(value) != set(baseline):
        raise invalid_profile_config()


def parse_complete_profile(config: dict, baseline: dict) -> tuple[dict, FormatConfig]:
    """Validate a full template copy and return both its storage and runtime forms."""

    _assert_same_keys(config, baseline)
    if config.get("template_id") != baseline.get("template_id"):
        raise invalid_profile_config()
    for key in ("name", "version", "flow_rules", "heading_rules"):
        if config.get(key) != baseline.get(key):
            raise invalid_profile_config()

    merged = deepcopy(baseline)
    incoming_global = config["global_settings"]
    baseline_global = baseline["global_settings"]
    _assert_same_keys(incoming_global, baseline_global)
    for key, expected in baseline_global.items():
        actual = incoming_global[key]
        if key not in EDITABLE_GLOBAL_SETTINGS and key != "header":
            if actual != expected:
                raise invalid_profile_config()
        elif key in EDITABLE_GLOBAL_SETTINGS:
            validate_editable_value(key, actual)
            merged["global_settings"][key] = deepcopy(actual)

    baseline_header = baseline_global.get("header")
    if baseline_header is not None:
        incoming_header = incoming_global.get("header")
        _assert_same_keys(incoming_header, baseline_header)
        for key, expected in baseline_header.items():
            actual = incoming_header[key]
            if key not in EDITABLE_HEADER_SETTINGS and actual != expected:
                raise invalid_profile_config()
            if key in EDITABLE_HEADER_SETTINGS:
                validate_editable_value(key, actual)
                merged["global_settings"]["header"][key] = deepcopy(actual)

    incoming_styles = config["style_rules"]
    baseline_styles = baseline["style_rules"]
    _assert_same_keys(incoming_styles, baseline_styles)
    for node, baseline_rule in baseline_styles.items():
        incoming_rule = incoming_styles[node]
        if not isinstance(incoming_rule, dict):
            raise invalid_profile_config()
        baseline_rule_keys = set(baseline_rule)
        allowed_rule_keys = baseline_rule_keys | {"properties", "extra"}
        if not baseline_rule_keys.issubset(incoming_rule) or not set(incoming_rule).issubset(allowed_rule_keys):
            raise invalid_profile_config()
        for key, expected in baseline_rule.items():
            if key not in {"properties", "extra"} and incoming_rule[key] != expected:
                raise invalid_profile_config()

        for container, editable in _STYLE_FIELDS.items():
            original = baseline_rule.get(container, {})
            incoming = incoming_rule.get(container, {})
            if not isinstance(incoming, dict) or not set(original).issubset(incoming):
                raise invalid_profile_config()
            for key, actual in incoming.items():
                if key in editable:
                    validate_editable_value(key, actual)
                    merged["style_rules"][node].setdefault(container, {})[key] = deepcopy(actual)
                elif key not in original or actual != original[key]:
                    raise invalid_profile_config()
    return merged, load_template_config_from_mapping(merged, source_path="<paper-profile>")


def resolve_paper_overlay(template_id: str, overlay: object) -> FormatConfig | None:
    """Apply only published, type-compatible scalars, including inherited style properties."""
    if overlay is None:
        return None
    if not isinstance(overlay, dict) or set(overlay) - {"template_id", "global_settings", "style_rules"}:
        raise invalid_profile_config()
    if overlay.get("template_id") != template_id:
        raise invalid_profile_config()
    details = template_details(template_id)
    candidate = template_mapping(template_id)

    def apply_scalars(incoming: object, exposed: object, target: object, known: frozenset[str]) -> None:
        if not isinstance(incoming, dict) or not isinstance(exposed, dict) or not isinstance(target, dict):
            raise invalid_profile_config()
        for key, value in incoming.items():
            if key not in exposed:
                raise invalid_profile_config()
            expected = exposed[key]
            if isinstance(expected, dict):
                children = EDITABLE_HEADER_SETTINGS if key == "header" else frozenset()
                apply_scalars(value, expected, target.get(key), children)
                continue
            if isinstance(value, (dict, list)) or value is None or isinstance(value, bool) != isinstance(expected, bool):
                raise invalid_profile_config()
            if isinstance(expected, (int, float)) and not isinstance(expected, bool):
                if not isinstance(value, (int, float)) or isinstance(value, bool):
                    raise invalid_profile_config()
            elif not isinstance(value, type(expected)):
                raise invalid_profile_config()
            if isinstance(value, str) and len(value) > 200:
                raise invalid_profile_config()
            # Newly published extensions retain their declared scalar type.
            # Known fields also obey the full profile's unit and range checks.
            if key in known:
                validate_editable_value(key, value)
            target[key] = deepcopy(value)

    incoming_global = overlay.get("global_settings", {})
    apply_scalars(incoming_global, details["global_settings"], candidate["global_settings"], EDITABLE_GLOBAL_SETTINGS)
    incoming_styles = overlay.get("style_rules", {})
    if not isinstance(incoming_styles, dict):
        raise invalid_profile_config()

    def effective_style(name: str, seen: set[str] | None = None) -> dict:
        rule = details["style_rules"].get(name)
        if not isinstance(rule, dict) or name in (seen or set()):
            return rule or {}
        next_seen = set(seen or set())
        next_seen.add(name)
        parent = effective_style(str(rule.get("inherit") or ""), next_seen) if rule.get("inherit") else {}
        return {
            "properties": {**parent.get("properties", {}), **rule.get("properties", {})},
            "extra": {**parent.get("extra", {}), **rule.get("extra", {})},
        }

    for name, incoming_rule in incoming_styles.items():
        if name not in details["style_rules"] or name not in candidate["style_rules"]:
            raise invalid_profile_config()
        if not isinstance(incoming_rule, dict) or set(incoming_rule) - {"properties", "extra"}:
            raise invalid_profile_config()
        for container, known in _STYLE_FIELDS.items():
            if container in incoming_rule:
                apply_scalars(
                    incoming_rule[container],
                    effective_style(name).get(container, {}),
                    candidate["style_rules"][name].setdefault(container, {}),
                    known,
                )
    return load_template_config_from_mapping(candidate, source_path="<paper-profile>")


def resolve_paper_profile(
    profile_store: PaperProfileStore,
    owner_id: str,
    profile_id: object,
    profile_revision: object,
) -> tuple[str, FormatConfig, int]:
    """Use one stored revision for both analysis and document preparation."""
    if not isinstance(profile_id, str) or not profile_id.strip():
        raise PaperError("PAPER_PROFILE_REQUIRED")
    if profile_revision is None:
        profile_revision = 0
    profile = profile_store.get(owner_id, profile_id)
    if profile_revision != profile["revision"]:
        raise PaperError("PAPER_PROFILE_CHANGED")
    return (
        profile["template_id"],
        load_template_config_from_mapping(
            profile["format_config"], source_path="<paper-profile>"
        ),
        profile["revision"],
    )
