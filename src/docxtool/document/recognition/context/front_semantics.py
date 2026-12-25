"""Soft semantic evidence for document-front lines.

The recognition pipeline still owns paragraph typing and decoding.  This
module only extracts small, explainable signals that can be combined with the
existing visual and structural evidence.  It deliberately does not maintain a
dictionary or an independent front-matter recognizer.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata
from typing import Any

from ...role_shape import (
    PERSON_NAME_RE,
    ROLE_HINT_RE,
    ROLE_ROOTS,
    is_person_name_suffix,
    parse_role_name_shape,
    person_name_shape_strength,
)
from ...text.dates import find_front_date_shapes
from ...text.front_matter import is_meeting_occasion_line, is_meeting_title_descriptor
from ...text.title_shapes import title_shape_match


_TIME_RE = re.compile(
    r"(?:\b(?:[01]?\d|2[0-3])\s*[:：]\s*[0-5]\d(?:\s*[:：]\s*[0-5]\d)?\b|(?:[01]?\d|2[0-3])\s*时(?:\s*[0-5]?\d\s*分)?)"
)
_TOKEN_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9×]{2,24}")
_ORGANIZATION_STRONG_ROOTS = (
    "人大常委会",
    "纪委监委",
    "监察委员会",
    "委员会",
    "办公厅",
    "办公室",
    "组织部",
    "宣传部",
    "统战部",
    "政法委",
    "党校",
    "纪委",
    "监委",
    "区委",
    "市委",
    "县委",
    "省委",
    "党委",
    "党组",
    "人大",
    "政协",
    "政府",
    "法院",
    "检察院",
    "中心",
    "协会",
    "集团",
    "公司",
    "医院",
    "大学",
    "学院",
    "学校",
    "社区",
    "村",
)
_ORGANIZATION_WEAK_ROOTS = ("局", "办", "处", "科", "所", "站", "机关", "部门", "单位")
_ORGANIZATION_ROOTS = tuple(
    sorted(
        (*_ORGANIZATION_STRONG_ROOTS, *_ORGANIZATION_WEAK_ROOTS),
        key=len,
        reverse=True,
    )
)
_ORGANIZATION_RE = re.compile(
    r"[\u4e00-\u9fffA-Za-z0-9]{1,24}(?:"
    + "|".join(re.escape(root) for root in _ORGANIZATION_ROOTS)
    + r")"
)
_GENERIC_COMMISSION_RE = re.compile(r"[\u4e00-\u9fff]{1,12}委$")
_LOCATION_SUFFIX_RE = re.compile(
    r"[\u4e00-\u9fff]{1,12}(?:自治区|自治州|街道|省|市|区|县|旗|乡|镇|村)$"
)
_LOCATION_VENUE_RE = re.compile(
    r"[\u4e00-\u9fffA-Za-z0-9×]{0,12}(?:报告厅|会议室|会场|基地|校区|广场|展览馆)$"
)
_PROVINCE_NAMES = frozenset({
    "北京", "天津", "上海", "重庆", "河北", "山西", "辽宁", "吉林", "黑龙江",
    "江苏", "浙江", "安徽", "福建", "江西", "山东", "河南", "湖北", "湖南",
    "广东", "海南", "四川", "贵州", "云南", "陕西", "甘肃", "青海", "台湾",
    "内蒙古", "广西", "西藏", "宁夏", "新疆", "香港", "澳门",
})
_PROVINCE_ABBREVIATIONS = frozenset(
    "京津沪渝冀晋辽吉黑苏浙皖闽赣鲁豫鄂湘粤琼川贵云陕甘青台蒙桂藏宁新"
)
_SENTENCE_ENDINGS = frozenset("。！？!?；;：:．.!……")
_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")
_SPACED_PERSON_SUFFIX_RE = re.compile(
    r"[\s\u3000]+(?P<name>\S+)$"
)


@dataclass(frozen=True)
class FrontEntity:
    """One independently extracted entity in a front line."""

    kind: str
    text: str
    start: int = 0
    end: int = 0
    score: float = 0.0
    evidence: tuple[str, ...] = ()

    def to_diagnostic(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "text": self.text,
            "start": self.start,
            "end": self.end,
            "score": round(self.score, 4),
            "evidence": list(self.evidence),
        }


@dataclass(frozen=True)
class FrontLineEvidence:
    """Independent soft scores and entities for one front candidate line."""

    title_score: float = 0.0
    metadata_score: float = 0.0
    role_person_score: float = 0.0
    date_meta_score: float = 0.0
    organization_score: float = 0.0
    location_score: float = 0.0
    meeting_occasion_score: float = 0.0
    body_score: float = 0.0
    entities: tuple[FrontEntity, ...] = ()
    evidence: tuple[str, ...] = ()

    @property
    def metadata_kind(self) -> str | None:
        """Return a compatibility hint only for sufficiently strong signals."""
        if self.role_person_score >= 0.62:
            return "role_name"
        if self.date_meta_score >= 0.52:
            return "date_line"
        if (
            max(self.organization_score, self.location_score) >= 0.52
            and self.title_score < 0.42
        ):
            return "author_line"
        return None

    def to_diagnostic(self) -> dict[str, Any]:
        return {
            "title_score": round(self.title_score, 4),
            "metadata_score": round(self.metadata_score, 4),
            "role_person_score": round(self.role_person_score, 4),
            "date_meta_score": round(self.date_meta_score, 4),
            "organization_score": round(self.organization_score, 4),
            "location_score": round(self.location_score, 4),
            "meeting_occasion_score": round(self.meeting_occasion_score, 4),
            "body_score": round(self.body_score, 4),
            "evidence": list(self.evidence),
            "entities": [entity.to_diagnostic() for entity in self.entities],
        }


def _raw_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    return str(
        getattr(value, "raw_text", None)
        or getattr(value, "normalized_text", None)
        or getattr(value, "compact_text", None)
        or getattr(value, "text", None)
        or ""
    )


def _normalise(value: Any) -> str:
    return _ZERO_WIDTH_RE.sub("", unicodedata.normalize("NFKC", _raw_text(value)))


def _compact(value: Any) -> str:
    return re.sub(r"\s+", "", _normalise(value))


def _locate(text: str, value: str, start: int = 0) -> tuple[int, int]:
    direct = text.find(value, start)
    if direct >= 0:
        return direct, direct + len(value)
    compact_text = re.sub(r"\s+", "", text)
    compact_start = compact_text.find(re.sub(r"\s+", "", value))
    if compact_start < 0:
        return 0, 0
    # Entity offsets are diagnostic only.  Mapping the compact offset back to
    # the spaced string keeps them useful without making extraction depend on
    # a particular whitespace layout.
    visible = 0
    raw_start = None
    raw_end = None
    for index, character in enumerate(text):
        if character.isspace():
            continue
        if visible == compact_start and raw_start is None:
            raw_start = index
        if visible == compact_start + len(re.sub(r"\s+", "", value)):
            raw_end = index
            break
        visible += 1
    if raw_start is None:
        return 0, 0
    return raw_start, raw_end if raw_end is not None else len(text)


def extract_front_entities(value: Any) -> tuple[FrontEntity, ...]:
    """Extract independent, explainable entities from one line.

    Organization and region roots are evidence, not a closed vocabulary.  A
    trailing token becomes a location only when it matches a weak geographic
    or venue shape; date/time context never promotes an arbitrary token.
    """
    text = _normalise(value)
    compact = re.sub(r"\s+", "", text)
    if not compact:
        return ()

    entities: list[FrontEntity] = []
    seen: set[tuple[str, str, int, int]] = set()

    def add(kind: str, entity_text: str, *, score: float, evidence: tuple[str, ...], start: int | None = None) -> None:
        entity_text = entity_text.strip()
        if not entity_text:
            return
        raw_start, raw_end = _locate(text, entity_text, start or 0)
        key = (kind, entity_text, raw_start, raw_end)
        if key in seen:
            return
        seen.add(key)
        entities.append(FrontEntity(kind, entity_text, raw_start, raw_end, score, evidence))

    date_matches = list(find_front_date_shapes(text))
    time_matches = list(_TIME_RE.finditer(text))
    for match in date_matches:
        add("DATE", match.group(), score=0.96, evidence=("date-shape",), start=match.start())
    for match in time_matches:
        add("TIME", match.group(), score=0.94, evidence=("time-shape",), start=match.start())

    parsed = parse_role_name_shape(compact)
    if parsed is not None:
        role_text, person_text = parsed
        strength = person_name_shape_strength(person_text)
        role_score = 0.86 if strength == "strong" else 0.68
        add("POSITION", role_text, score=role_score, evidence=("role-name-shape",))
        add("PERSON", person_text, score=0.86 if strength == "strong" else 0.64, evidence=("role-name-shape",))

    for match in ROLE_HINT_RE.finditer(compact):
        add("POSITION", match.group(), score=0.54, evidence=("role-hint-evidence",), start=match.start())

    # Keep whitespace as a weak boundary here.  Removing it would merge two
    # adjacent organization names into one artificial match; role parsing
    # above intentionally uses the compact form because role/name shapes may
    # be written without spaces.
    entity_text = re.sub(r"[，、,;；|]+", " ", text)
    organization_matches = list(_ORGANIZATION_RE.finditer(entity_text))
    for match in organization_matches:
        matched_text = match.group()
        root = next(
            (candidate for candidate in _ORGANIZATION_ROOTS if matched_text.endswith(candidate)),
            None,
        )
        prefix_length = len(matched_text) - len(root or "")
        strong_root = bool(root in _ORGANIZATION_STRONG_ROOTS and prefix_length >= 2)
        weak_prefix = bool(root in _ORGANIZATION_STRONG_ROOTS and prefix_length == 1)
        add(
            "ORGANIZATION",
            matched_text,
            score=0.68 if strong_root else (0.42 if weak_prefix else 0.46),
            evidence=(
                "organization-strong-root"
                if strong_root
                else "organization-weak-prefix" if weak_prefix else "organization-weak-root",
            ),
            start=match.start(),
        )

    # Generic commission abbreviations are common organization shapes.  The
    # whole-token shape and role-root exclusion keep this as bounded weak
    # evidence instead of promoting every string that merely ends in ``委``.
    for match in _TOKEN_RE.finditer(entity_text):
        token = match.group()
        if (
            token in _ORGANIZATION_ROOTS
            or _GENERIC_COMMISSION_RE.fullmatch(token) is None
            or any(
                root.endswith("委") and token.endswith(root)
                for root in ROLE_ROOTS
            )
        ):
            continue
        add(
            "ORGANIZATION",
            token,
            score=0.46,
            evidence=("organization-generic-commission",),
            start=match.start(),
        )

    # A copied front byline may contain only an organization and an anonymised
    # person name (for example ``区政协  xx``), without an explicit role root.
    # Keep this as a soft entity shape instead of broadening the canonical role
    # vocabulary or treating every organization line as a role/name line.
    for match in organization_matches:
        suffix = entity_text[match.end():]
        person_match = _SPACED_PERSON_SUFFIX_RE.fullmatch(suffix)
        if person_match is None:
            continue
        person_text = person_match.group("name")
        if PERSON_NAME_RE.fullmatch(person_text) is None:
            continue
        strength = person_name_shape_strength(person_text)
        if strength is None or any(root in person_text for root in _ORGANIZATION_ROOTS):
            continue
        add(
            "PERSON",
            person_text,
            score=0.78 if strength == "strong" else 0.60,
            evidence=("organization-person-shape",),
            start=match.end() + person_match.start("name"),
        )

    # Exact roots still carry useful diagnostics (for example a standalone
    # ``纪委监委``), but without an organization prefix they remain too weak
    # to decide an author line on their own.
    for match in _TOKEN_RE.finditer(entity_text):
        token = match.group()
        if token not in _ORGANIZATION_ROOTS:
            continue
        add(
            "ORGANIZATION",
            token,
            score=0.34,
            evidence=("organization-root-only",),
            start=match.start(),
        )

    for match in _TOKEN_RE.finditer(entity_text):
        location_text = match.group()
        compact_location = re.sub(r"\s+", "", location_text)
        if _LOCATION_SUFFIX_RE.fullmatch(compact_location):
            location_score = 0.62
            location_evidence = ("location-suffix-evidence",)
        elif _LOCATION_VENUE_RE.fullmatch(compact_location):
            location_score = 0.60
            location_evidence = ("location-venue-evidence",)
        elif compact_location in _PROVINCE_NAMES:
            location_score = 0.56
            location_evidence = ("location-province-evidence",)
        else:
            continue
        if any(
            entity.kind == "ORGANIZATION"
            and entity.text == location_text
            for entity in entities
        ):
            continue
        add(
            "LOCATION",
            location_text,
            score=location_score,
            evidence=location_evidence,
            start=match.start(),
        )

    if compact in _PROVINCE_ABBREVIATIONS:
        add(
            "LOCATION",
            compact,
            score=0.48,
            evidence=("location-province-abbreviation",),
        )

    centered_context = bool(
        getattr(value, "is_centered", False)
        or getattr(value, "centered", False)
        or str(getattr(value, "alignment", "") or "").casefold() in {"center", "centered"}
    )
    if not entities and is_person_name_suffix(compact) and (
        len(compact) <= 3 or (centered_context and len(compact) == 4)
    ):
        evidence = ("bare-person-shape",) if len(compact) <= 3 else (
            "bare-person-shape",
            "centered-context",
        )
        add("PERSON", compact, score=0.42 if len(compact) <= 3 else 0.38, evidence=evidence)

    entities.sort(key=lambda entity: (entity.start, entity.end, entity.kind))
    return tuple(entities)


def _feature_bool(value: Any, *names: str) -> bool:
    return any(bool(getattr(value, name, False)) for name in names)


def _adjacent_metadata(value: Any) -> bool:
    entities = extract_front_entities(value)
    return any(
        entity.kind in {"ORGANIZATION", "POSITION", "PERSON", "DATE", "TIME", "LOCATION"}
        and entity.score >= 0.60
        for entity in entities
    )


def score_front_line(
    value: Any,
    previous: Any = None,
    following: Any = None,
    *,
    body_size: float | None = None,
    before_body: bool = True,
) -> FrontLineEvidence:
    """Return independent soft scores for title, metadata and body evidence."""
    text = _normalise(value)
    compact = re.sub(r"\s+", "", text)
    if not compact:
        return FrontLineEvidence()

    entities = extract_front_entities(value)
    feature = value if not isinstance(value, str) else None
    centered = _feature_bool(feature, "is_centered", "centered") if feature is not None else False
    bold = _feature_bool(feature, "is_bold") or (getattr(feature, "bold_char_ratio", 0.0) or 0.0) >= 0.5 if feature is not None else False
    style = re.sub(r"\s+", "", str(getattr(feature, "style_name", "") or "").casefold()) if feature is not None else ""
    title_shape = float(getattr(feature, "title_shape_score", 0.0) or 0.0) if feature is not None else 0.0
    canonical_title_shape, canonical_title_tier, canonical_title_type = title_shape_match(compact)
    size = getattr(feature, "weighted_font_size", None) or getattr(feature, "font_size_pt", None) if feature is not None else None
    text_length = int(getattr(feature, "text_length", len(compact)) or len(compact)) if feature is not None else len(compact)
    ends_sentence = bool(getattr(feature, "ends_with_sentence_punctuation", False)) if feature is not None else bool(compact[-1] in _SENTENCE_ENDINGS)

    evidence: list[str] = ["front-semantic"]
    title_score = 0.0
    if text_length <= 60 and not ends_sentence:
        title_score += 0.20
        evidence.append("short-nonprose-shape")
    if centered:
        title_score += 0.25
        evidence.append("centered")
    if style in {"title", "标题", "subtitle", "副标题"}:
        title_score += 0.20
        evidence.append("title-style")
    if title_shape >= 0.5:
        title_score += 0.16
        evidence.append("title-shape")
    if canonical_title_shape:
        title_score += {
            "strong": 0.16,
            "medium": 0.10,
            "weak": 0.04,
        }.get(canonical_title_tier, 0.0)
        evidence.append(
            "canonical-title-shape"
            if canonical_title_type is None
            else f"canonical-title-shape:{canonical_title_type}"
        )
    meeting_occasion_score = 0.86 if is_meeting_occasion_line(compact) else 0.0
    if meeting_occasion_score:
        evidence.append("meeting-occasion-shape")
    if is_meeting_title_descriptor(compact):
        evidence.append("meeting-title-shape")
    elif any(is_meeting_title_descriptor(compact[m.end():]) for m in find_front_date_shapes(compact)):
        evidence.append("meeting-title-shape")
    if bold:
        title_score += 0.07
        evidence.append("bold")
    if body_size and size and float(size) >= float(body_size) + 1:
        title_score += 0.10
        evidence.append("larger-than-body")
    if previous is not None and _adjacent_metadata(previous):
        title_score += 0.25
        evidence.append("previous-front-metadata-context")
    if following is not None and _adjacent_metadata(following):
        title_score += 0.12
        evidence.append("following-front-metadata-context")
    if text_length > 72:
        title_score -= 0.20

    position_entities = [entity for entity in entities if entity.kind == "POSITION"]
    person_entities = [entity for entity in entities if entity.kind == "PERSON"]
    organization_entities = [entity for entity in entities if entity.kind == "ORGANIZATION"]
    date_entities = [entity for entity in entities if entity.kind == "DATE"]
    time_entities = [entity for entity in entities if entity.kind == "TIME"]
    location_entities = [entity for entity in entities if entity.kind == "LOCATION"]

    role_person_score = 0.0
    parsed_role = parse_role_name_shape(compact)
    parsed_role_strength = (
        person_name_shape_strength(parsed_role[1])
        if parsed_role is not None
        else None
    )
    if position_entities:
        role_person_score += 0.42
        evidence.append("entity-position")
    if person_entities:
        role_person_score += 0.38
        evidence.append("entity-person")
    if position_entities and person_entities:
        role_person_score += 0.16
        evidence.append("role-person-pair")
    if any("organization-person-shape" in entity.evidence for entity in person_entities):
        role_person_score += 0.24
        evidence.append("organization-person-pair")
    if parsed_role_strength == "weak":
        # A role-hint suffix followed by arbitrary prose is useful context,
        # but not enough to promote a line to the compatibility role_name
        # type.  Keep it as soft evidence for the decoder.
        role_person_score *= 0.42
        evidence.append("weak-role-person-shape")
    role_person_score = min(1.0, role_person_score)

    date_meta_score = 0.0
    if date_entities:
        date_meta_score += 0.58
        evidence.append("entity-date")
    if time_entities:
        date_meta_score += 0.14
        evidence.append("entity-time")
    if location_entities:
        evidence.append("entity-location")
        if date_entities or time_entities:
            date_meta_score += 0.10
    if "meeting-title-shape" in evidence and (date_entities or time_entities):
        date_meta_score = max(date_meta_score + 0.20, 0.75)
    date_meta_score = min(1.0, date_meta_score)

    location_score = max(
        (entity.score for entity in location_entities),
        default=0.0,
    )

    strong_organization_count = sum(
        "organization-strong-root" in entity.evidence
        for entity in organization_entities
    )
    weak_organization_count = sum(
        any(
            marker in entity.evidence
            for marker in (
                "organization-weak-root",
                "organization-weak-prefix",
                "organization-generic-commission",
            )
        )
        for entity in organization_entities
    )
    root_only_organization_count = sum(
        "organization-root-only" in entity.evidence
        for entity in organization_entities
    )
    if strong_organization_count:
        organization_score = 0.46 + 0.14 * min(2, strong_organization_count - 1)
        organization_score += 0.04 * min(2, weak_organization_count)
    elif weak_organization_count:
        organization_score = 0.36 + 0.08 * min(2, weak_organization_count - 1)
    elif root_only_organization_count:
        organization_score = 0.28
    else:
        organization_score = 0.0
    if organization_entities:
        evidence.append("entity-organization")
    if strong_organization_count + weak_organization_count > 1:
        evidence.append("multiple-organizations")
    organization_score = min(1.0, organization_score)

    metadata_score = min(
        1.0,
        max(
            role_person_score,
            date_meta_score,
            organization_score,
            location_score,
            meeting_occasion_score,
        ),
    )
    if metadata_score >= 0.45:
        evidence.append("front-metadata")
    if metadata_score >= 0.55:
        title_score -= 0.16

    body_score = 0.0
    if ends_sentence:
        body_score += 0.46 if not centered else 0.20
        evidence.append("sentence-boundary")
    if compact.endswith("……") or compact.endswith("..."):
        body_score += 0.12
        evidence.append("ellipsis-boundary")
    if text_length >= 24:
        body_score += 0.18
    if text_length >= 40:
        body_score += 0.12
    if not centered and not entities and text_length >= 8:
        body_score += 0.08
    body_score -= min(0.35, metadata_score * 0.35 + title_score * 0.10)
    if before_body and metadata_score >= 0.45:
        body_score -= 0.05

    def bounded(score: float) -> float:
        return min(1.0, max(0.0, score))

    return FrontLineEvidence(
        title_score=bounded(title_score),
        metadata_score=bounded(metadata_score),
        role_person_score=bounded(role_person_score),
        date_meta_score=bounded(date_meta_score),
        organization_score=bounded(organization_score),
        location_score=bounded(location_score),
        meeting_occasion_score=bounded(meeting_occasion_score),
        body_score=bounded(body_score),
        entities=entities,
        evidence=tuple(dict.fromkeys(evidence)),
    )
