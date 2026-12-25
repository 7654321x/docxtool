from __future__ import annotations

from itertools import permutations
import random

import pytest

from docxtool.document.recognition import apply_recognition
from docxtool.document.recognition.context.front_semantics import (
    extract_front_entities,
    score_front_line,
)
from docxtool.document.role_shape import parse_role_name_shape
from docxtool.document.text.title_shapes import title_shape_match
from tests.support.recognition_helpers import _document, _paragraph


def _recognize_front(lines: list[str]):
    data = _document(
        *[_paragraph(text, "body", index) for index, text in enumerate(lines)]
    )
    apply_recognition(data)
    return data


def test_front_entities_extract_date_time_location_on_one_line() -> None:
    entities = extract_front_entities("2025年05月15日 19:36 四川")

    assert {(entity.kind, entity.text) for entity in entities} >= {
        ("DATE", "2025年05月15日"),
        ("TIME", "19:36"),
        ("LOCATION", "四川"),
    }


@pytest.mark.parametrize("tail", ["星期四", "第三期", "培训班"])
def test_date_following_metadata_does_not_become_location(tail: str) -> None:
    entities = extract_front_entities(f"2025年05月15日 {tail}")

    assert not any(entity.kind == "LOCATION" for entity in entities)
    assert any(entity.kind == "DATE" for entity in entities)


def test_standalone_province_name_is_weak_location_evidence() -> None:
    entities = extract_front_entities("四川")

    assert any(
        entity.kind == "LOCATION"
        and entity.text == "四川"
        and "location-province-evidence" in entity.evidence
        for entity in entities
    )

    evidence = score_front_line("四川")
    assert evidence.location_score >= 0.52
    assert evidence.metadata_score >= evidence.location_score


def test_front_date_shape_accepts_chinese_parentheses_and_trailing_metadata() -> None:
    entities = extract_front_entities("（二〇二六年九月二十二日） 19:36 四川")

    assert any(entity.kind == "DATE" for entity in entities)
    assert any(entity.kind == "TIME" for entity in entities)
    assert any(entity.kind == "LOCATION" for entity in entities)


def test_front_entities_extract_organization_position_and_person() -> None:
    entities = extract_front_entities("东兴区人大常委会党组书记、主任 陈泽清")

    assert {entity.kind for entity in entities} >= {
        "ORGANIZATION",
        "POSITION",
        "PERSON",
    }
    assert any(entity.text == "陈泽清" for entity in entities if entity.kind == "PERSON")


def test_front_entities_extract_spaced_organization_and_redacted_person() -> None:
    entities = extract_front_entities("区政协  xx")

    assert {entity.kind for entity in entities} >= {"ORGANIZATION", "PERSON"}
    assert any(
        entity.kind == "PERSON"
        and entity.text == "xx"
        and "organization-person-shape" in entity.evidence
        for entity in entities
    )


@pytest.mark.parametrize(
    "text",
    [
        "东兴区委党校",
        "市委组织部",
        "纪委监委",
        "区人大常委会",
        "县委办公室",
        "党委宣传部",
    ],
)
def test_organization_roots_supply_explainable_evidence(text: str) -> None:
    assert any(entity.kind == "ORGANIZATION" for entity in extract_front_entities(text))


@pytest.mark.parametrize(
    "text",
    ["发改委", "卫健委", "编委", "工委", "教育工委"],
)
def test_generic_commission_shape_supplies_weak_organization_evidence(text: str) -> None:
    entities = extract_front_entities(text)

    assert any(
        entity.kind == "ORGANIZATION"
        and "organization-generic-commission" in entity.evidence
        for entity in entities
    )


def test_generic_commission_shape_excludes_role_root_conflicts() -> None:
    entities = extract_front_entities("常委")

    assert not any(
        entity.kind == "ORGANIZATION"
        and "organization-generic-commission" in entity.evidence
        for entity in entities
    )


@pytest.mark.parametrize(
    "text",
    [
        "总工 张三",
        "召集人/联系人 张三",
        "审定人、审核人 张三",
        "研究员·教授 张三",
        "董事长兼监事长张三",
        "主任科员\\兼调研员张三",
        "主持人和主讲人张三",
    ],
)
def test_role_shape_uses_canonical_roots_and_connectors(text: str) -> None:
    parsed = parse_role_name_shape(text)

    assert parsed is not None
    assert parsed[1] == "张三"


@pytest.mark.parametrize(
    ("text", "expected_tier"),
    [
        ("心得体会", "strong"),
        ("专题发言提纲", "strong"),
        ("研讨发言", "strong"),
        ("调研报告", "strong"),
        ("年度专题材料", "medium"),
        ("关于××工作的报告", "strong"),
        ("情况报告", "strong"),
        ("整改方案", "medium"),
        ("年度工作要点", "medium"),
        ("培训感悟", "medium"),
        ("发言稿", "strong"),
    ],
)
def test_title_shapes_are_soft_and_canonical(text: str, expected_tier: str) -> None:
    score, tier, _ = title_shape_match(text)

    assert score >= 0.30
    assert tier == expected_tier


def test_generic_title_suffix_without_compound_evidence_stays_weak() -> None:
    score, tier, _ = title_shape_match("普通材料")

    assert score < 0.5
    assert tier == "weak"


def test_single_organization_enters_beam_as_author_candidate() -> None:
    data = _recognize_front(
        [
            "东兴区委党校",
            "正文内容已经开始，现将有关事项说明如下。",
        ]
    )
    trace_types = {
        candidate["type"]
        for candidate in data.recognition_diagnostics["candidate_trace"][0]["candidates"]
    }

    assert "author_line" in trace_types


@pytest.mark.parametrize("location", ["四川", "××报告厅"])
def test_standalone_location_beats_inherited_title_continuation(location: str) -> None:
    data = _recognize_front(
        [
            "专题辅导",
            location,
            "正文内容已经开始，现将有关事项说明如下。",
        ]
    )

    assert data.paragraphs[1].type_id == "author_line"
    trace = data.recognition_diagnostics["candidate_trace"][1]
    assert any(
        item["type"] == "author_line"
        and "front-location-soft-score" in item["evidence"]
        for item in trace["candidates"]
    )


def test_date_time_location_keeps_date_candidate_priority() -> None:
    data = _recognize_front(
        [
            "专题辅导",
            "2025年05月15日 19:36 四川",
            "正文内容已经开始，现将有关事项说明如下。",
        ]
    )

    assert data.paragraphs[1].type_id == "date_line"
    evidence = data.recognition_diagnostics["document_context"]["front_line_evidence"][1]
    assert evidence["location_score"] >= 0.52
    assert any(entity["kind"] == "LOCATION" for entity in evidence["entities"])


def test_spaced_organization_person_line_beats_inherited_title_continuation() -> None:
    data = _recognize_front(
        [
            "2026年秋季主体班",
            "中青年干部培训班学习心得体会",
            "区政协  xx",
            "正文内容已经开始，现将有关事项说明如下。",
        ]
    )

    assert data.paragraphs[2].type_id == "role_name"
    evidence = data.recognition_diagnostics["document_context"]["front_line_evidence"][2]
    assert "organization-person-pair" in evidence["evidence"]
    assert any(
        item["type"] == "role_name"
        and item["source"] == "front-metadata"
        for item in data.recognition_diagnostics["candidate_trace"][2]["candidates"]
    )


def test_role_and_organization_scores_enter_beam_as_competing_candidates() -> None:
    data = _recognize_front(
        [
            "东兴区委党校党组书记、主任 张三",
            "正文内容已经开始，现将有关事项说明如下。",
        ]
    )
    candidates = data.recognition_diagnostics["candidate_trace"][0]["candidates"]
    candidate_types = {candidate["type"] for candidate in candidates}

    assert {"role_name", "author_line"} <= candidate_types
    assert any(
        candidate["source"] == "front-metadata"
        and "front-role-soft-score" in candidate["evidence"]
        for candidate in candidates
    )


def test_body_words_that_resemble_metadata_remain_body() -> None:
    data = _recognize_front(
        [
            "正文中的办公室提出材料报告，四川方面随后说明。",
            "后续正文继续说明工作安排并完成情况反馈。",
        ]
    )

    assert [paragraph.type_id for paragraph in data.paragraphs] == ["body", "body"]


@pytest.mark.parametrize(
    "text",
    [
        "正文正在研究整改方案并持续推进落实。",
        "本段总结年度工作要点并说明后续计划。",
        "培训感悟在正文中作为普通词语出现。",
        "有关报告内容将在下文进一步说明。",
        "市发改委正在推进项目建设并报告进展。",
    ],
)
def test_title_and_commission_words_inside_prose_remain_body(text: str) -> None:
    data = _recognize_front(
        [
            text,
            "后续正文继续说明工作安排并完成情况反馈。",
        ]
    )

    assert [paragraph.type_id for paragraph in data.paragraphs] == ["body", "body"]


def test_front_line_scores_remain_soft_and_contextual() -> None:
    title = score_front_line(
        "两弹精神铸忠魂 锤炼本领启新程",
        following="东兴区委党校 内江党校",
    )
    metadata = score_front_line("2025年05月15日 19:36 四川")
    body = score_front_line("正文内容已经开始，现将有关事项说明如下。")

    assert title.title_score > title.body_score
    assert metadata.metadata_score > metadata.body_score
    assert metadata.date_meta_score >= 0.5
    assert body.body_score > body.metadata_score


def test_front_metadata_permutations_keep_body_start_and_core_semantics() -> None:
    metadata = (
        "两弹精神铸忠魂 锤炼本领启新程",
        "东兴区委党校 内江党校",
        "2025年05月15日 19:36 四川",
    )
    body = "正文内容已经开始，现将有关事项说明如下，请结合实际抓好落实。"

    for order in permutations(metadata):
        lines = [*order, body]
        data = _recognize_front(lines)
        context = data.recognition_diagnostics["document_context"]

        assert context["body_start"] == 3
        assert set(context["front_matter_positions"]) == {0, 1, 2}
        assert data.paragraphs[lines.index(body)].type_id == "body"
        assert data.paragraphs[lines.index("2025年05月15日 19:36 四川")].type_id == "date_line"
        assert data.paragraphs[lines.index("东兴区委党校 内江党校")].type_id == "author_line"
        assert data.paragraphs[lines.index("两弹精神铸忠魂 锤炼本领启新程")].type_id in {
            "title",
            "title_cont",
        }


def test_front_metadata_random_deletion_spacing_and_blank_lines() -> None:
    rng = random.Random(20260922)
    title = "两弹精神铸忠魂   锤炼本领启新程"
    optional = [
        "东兴区委党校   内江党校",
        "2025年05月15日 19:36 四川",
    ]
    body = "正文内容已经开始，现将有关事项说明如下，请结合实际抓好落实。"

    for _ in range(10):
        selected = [line for line in optional if rng.choice((True, False))]
        front = [title, *selected]
        rng.shuffle(front)
        if rng.choice((True, False)):
            front.insert(rng.randrange(len(front) + 1), "")
        lines = [*front, body]
        data = _recognize_front(lines)
        context = data.recognition_diagnostics["document_context"]
        body_index = lines.index(body)

        assert context["body_start"] == body_index
        assert body_index not in context["front_matter_positions"]
        for index, line in enumerate(lines):
            if not line:
                continue
            if "2025年05月15日" in line:
                assert data.paragraphs[index].type_id == "date_line"
            if "党校" in line:
                assert data.paragraphs[index].type_id == "author_line"


def test_front_semantics_diagnostics_are_additive() -> None:
    data = _recognize_front(
        [
            "专题辅导",
            "东兴区人大常委会党组书记、主任 陈泽清",
            "2026年9月22日",
            "正文内容已经开始，现将有关事项说明如下。",
        ]
    )
    context = data.recognition_diagnostics["document_context"]

    assert context["body_start"] == 3
    evidence_by_position = {
        item["position"]: item for item in context["front_line_evidence"]
    }
    assert {entity["kind"] for entity in evidence_by_position[1]["entities"]} >= {
        "POSITION",
        "PERSON",
    }
    assert evidence_by_position[2]["date_meta_score"] >= 0.5
