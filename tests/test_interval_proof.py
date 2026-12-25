import pytest

from docxtool.document.verification.interval_proof import Binding, Interval, Key, Owner, State, verify


BODY = Owner("main", 5)
HEADER = Owner("header", 5)
BOLD = Key(BODY, "bold", "latin")
SIZE = Key(BODY, "size_pt", "latin")
BIND = Binding("web-docxtool", "profile:23", "plan:8")
EDGES = {BODY: {0, 1, 3, 4}, HEADER: {0, 1, 4}}  # offset 2 is inside a surrogate pair


def run(expected, actual, actual_binding=BIND):
    return [(x.start, x.end, x.state, x.reason) for x in verify(
        expected, actual, expected_binding=BIND, actual_binding=actual_binding, boundaries=EDGES,
    )]


def test_same_style_partition_matches_but_emoji_only_mismatch_is_reported_at_exact_span():
    expected = [Interval(BOLD, 0, 4, True)]
    same = [Interval(BOLD, a, b, True) for a, b in ((0, 1), (1, 3), (3, 4))]
    assert [state for _, _, state, _ in run(expected, same)] == [State.MATCH] * 3
    same[1] = Interval(BOLD, 1, 3, False)
    actual = run(expected, same)
    assert actual[1] == (1, 3, State.MISMATCH, "different_value")


def test_missing_field_or_wrong_story_and_script_cannot_be_signalled_as_verified():
    expected = [Interval(BOLD, 0, 4, True)]
    actual = [Interval(Key(HEADER, "bold", "latin"), 0, 4, True),
              Interval(Key(BODY, "bold", "complex"), 0, 4, True),
              Interval(BOLD, 0, 1, True), Interval(BOLD, 3, 4, True, known=False)]
    observed = run(expected, actual)
    assert observed[1] == (1, 3, State.NEEDS_MORE_EVIDENCE, "uncovered_interval")
    assert observed[2] == (3, 4, State.NEEDS_MORE_EVIDENCE, "unknown_actual_value")


@pytest.mark.parametrize("wrong", [
    Binding("wps-builtin", "profile:23", "plan:8"),
    Binding("web-docxtool", "profile:23", "plan:9"),
    Binding("web-docxtool", "profile:24", "plan:8"),
])
def test_matching_scalar_never_hides_wrong_binding(wrong):
    cells = [Interval(BOLD, 0, 4, True)]
    assert run(cells, cells, wrong) == [(0, 4, State.NEEDS_MORE_EVIDENCE, "wrong_binding")]


def test_overlapping_observed_or_split_surrogate_never_proves_format():
    expected = [Interval(BOLD, 0, 4, True)]
    for actual in ([Interval(BOLD, 0, 4, True), Interval(BOLD, 1, 3, True)], [Interval(BOLD, 0, 2, True)]):
        assert run(expected, actual) == [(0, 4, State.NEEDS_MORE_EVIDENCE, "ambiguous_actual_span")]


def test_field_units_must_be_already_normalized_and_do_not_assume_bool_equals_int():
    e = [Interval(SIZE, 0, 4, 12.0)]
    assert run(e, [Interval(Key(BODY, "size", "characters"), 0, 4, 12.0)])[0][2] == State.NEEDS_MORE_EVIDENCE
    e = [Interval(BOLD, 0, 4, True)]
    assert run(e, [Interval(BOLD, 0, 4, 1)])[0][2] == State.MISMATCH


def test_conflicting_predeclared_source_coverage_is_not_accepted():
    with pytest.raises(ValueError, match="expected interval"):
        run([Interval(BOLD, 0, 4, True), Interval(BOLD, 1, 3, False)], [])
