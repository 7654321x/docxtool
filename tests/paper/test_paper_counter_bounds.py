"""Regression for Chinese heading counters beyond ninety-nine."""

import pytest

from apps.paper.engine.formatter import _format_counter, _to_chinese_numeral


@pytest.mark.parametrize(
    ("count", "expected"),
    [
        (0, "零"), (9, "九"), (10, "十"), (19, "十九"),
        (20, "二十"), (99, "九十九"), (100, "一百"),
        (101, "一百零一"), (110, "一百一十"),
        (999, "九百九十九"), (1000, "一千"),
        (10001, "一万零一"), (100000, "十万"),
        (1000000, "一百万"), (100000000, "一亿"),
    ],
)
def test_chinese_heading_counter_converts_long_documents(count, expected):
    assert _to_chinese_numeral(count) == expected
    assert _format_counter(count, "第{n}节", "中文") == f"第{expected}节"
