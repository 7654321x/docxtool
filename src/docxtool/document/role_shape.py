"""Shared structural evidence for front-matter role and person lines."""

from __future__ import annotations

import re


ROLE_ROOTS = (
    "党组成员",
    "党委委员",
    "党工委委员",
    "总会计师",
    "总经济师",
    "主任科员",
    "监事长",
    "董事长",
    "总工程师",
    "召集人",
    "联系人",
    "审定人",
    "审核人",
    "签发人",
    "调研员",
    "巡视员",
    "研究员",
    "教授",
    "讲师",
    "主持人",
    "主讲人",
    "国务委员",
    "副总经济师",
    "副总会计师",
    "副总工程师",
    "司令员",
    "参谋长",
    "大法官",
    "大检察官",
    "副总理",
    "总理",
    "副省长",
    "省长",
    "副州长",
    "州长",
    "副盟长",
    "盟长",
    "副旗长",
    "旗长",
    "书记",
    "主任",
    "主席",
    "部长",
    "局长",
    "处长",
    "科长",
    "司长",
    "厅长",
    "市长",
    "县长",
    "区长",
    "镇长",
    "乡长",
    "院长",
    "检察长",
    "校长",
    "政委",
    "组长",
    "队长",
    "秘书长",
    "委员",
    "常委",
    "负责人",
    "经理",
    "总监",
    "工程师",
    "专员",
    "督导员",
    "顾问",
    "总工",
    "同志",
    "代表",
    "科员",
)
ROLE_HINT_RE = re.compile(
    "(?:" + "|".join(sorted((re.escape(item) for item in ROLE_ROOTS), key=len, reverse=True)) + ")"
)
# ``x``/``X``/``×`` are common redaction placeholders in imported samples and
# should retain the same structural meaning as an anonymised Chinese name.
# This is a shape rule only; it does not add a name dictionary.
_PERSON_NAME_PATTERN = r"(?:[\u4e00-\u9fff×Xx•●]{2,4}|[\u4e00-\u9fff×Xx•●]{1,2}·[\u4e00-\u9fff×Xx•●]{1,2})"
PERSON_NAME_RE = re.compile(_PERSON_NAME_PATTERN + r"$")
NON_PERSON_SUFFIX_RE = re.compile(
    r"(?:报告|总结|方案|计划|意见|通知|办法|材料|讲话|发言|纪要|决定|"
    r"决议|规定|制度|会议|工作|调研|分析|安排|部署|说明|情况)$"
)
_ROLE_CONNECTION_SUFFIX_RE = re.compile(r"(?:[、，,/／\\＼&·\-—]|兼|及|和|与)+$")
_SPACED_NAME_RE = re.compile(
    r"(?P<separator>[\s\u3000]+)(?P<name>" + _PERSON_NAME_PATTERN + r")$"
)
_COMPOUND_SURNAMES = frozenset({
    "欧阳", "太史", "端木", "上官", "司马", "东方", "独孤", "南宫",
    "万俟", "闻人", "夏侯", "诸葛", "尉迟", "公羊", "赫连", "澹台",
    "皇甫", "宗政", "濮阳", "公冶", "太叔", "申屠", "公孙", "慕容",
    "仲孙", "钟离", "长孙", "宇文", "司徒", "鲜于", "司空", "闾丘",
    "子车", "亓官", "司寇", "巫马", "公西", "颛孙", "壤驷", "公良",
    "漆雕", "乐正", "宰父", "谷梁", "拓跋", "夹谷", "轩辕", "令狐",
    "段干", "百里", "呼延", "东郭", "南门", "羊舌", "微生", "梁丘",
    "左丘", "东门", "西门", "第五",
})


def has_role_hint(text: str) -> bool:
    """Return whether text contains a generic personal role expression."""
    return bool(ROLE_HINT_RE.search(re.sub(r"\s+", "", text or "")))


def is_person_name_suffix(text: str) -> bool:
    """Return whether a short suffix is name-shaped rather than document-shaped."""
    value = re.sub(r"\s+", "", text or "")
    return bool(PERSON_NAME_RE.fullmatch(value) and not NON_PERSON_SUFFIX_RE.search(value))


def person_name_shape_strength(text: str) -> str | None:
    """Return ``strong`` or ``weak`` for a structurally valid name suffix."""
    value = re.sub(r"\s+", "", text or "")
    if not is_person_name_suffix(value):
        return None
    if len(value) <= 3 or "·" in value or any(mark in value for mark in "×Xx•●"):
        return "strong"
    if len(value) == 4 and value[:2] in _COMPOUND_SURNAMES:
        return "strong"
    return "weak"


def _role_expression_ends_at_boundary(value: str) -> bool:
    role_expression = _ROLE_CONNECTION_SUFFIX_RE.sub("", value.rstrip())
    matches = list(ROLE_HINT_RE.finditer(role_expression))
    return bool(matches and matches[-1].end() == len(role_expression))


def parse_role_name_shape(text: str) -> tuple[str, str] | None:
    """Split a role/name line only when the role ends at the name boundary."""
    value = (text or "").strip()
    if not value:
        return None

    spaced = _SPACED_NAME_RE.search(value)
    if spaced is not None:
        role_expression = value[:spaced.start("separator")].rstrip()
        person_name = spaced.group("name")
        if (
            _role_expression_ends_at_boundary(role_expression)
            and is_person_name_suffix(person_name)
        ):
            return role_expression, person_name
        return None

    compact = re.sub(r"\s+", "", value)
    weak_candidate: tuple[str, str] | None = None
    for start in range(max(1, len(compact) - 5), len(compact)):
        person_name = compact[start:]
        role_expression = compact[:start]
        if (
            is_person_name_suffix(person_name)
            and _role_expression_ends_at_boundary(role_expression)
        ):
            candidate = (role_expression, person_name)
            if person_name_shape_strength(person_name) == "strong":
                return candidate
            weak_candidate = candidate
    return weak_candidate


def has_compact_role_name_shape(text: str) -> bool:
    """Return whether a role is immediately followed by a name-shaped suffix."""
    value = text or ""
    return not bool(re.search(r"\s", value)) and parse_role_name_shape(value) is not None
