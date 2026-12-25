"""Common profile identity normalization without coupling domain errors."""

import pytest

from docxtool.profile_identity import (
    MAX_PROFILE_NAME_CHARS,
    ProfileIdentityError,
    normalize_owner_id,
    normalize_profile_name,
)
from apps.paper.profile_store import (
    PaperProfileError,
    _owner_id as paper_owner,
    _profile_name as paper_name,
)
from apps.wps.format_profile_store import (
    FormatProfileError,
    _owner_id as wps_owner,
    _profile_name as wps_name,
)


@pytest.mark.parametrize("raw,expected", [
    ("  abc  ", "abc"),
    ("\t用户-甲\n", "用户-甲"),
    (123, "123"),
    (None, ""),
    ("", ""),
    (False, ""),
])
def test_owner_normalization_and_domain_error_codes(raw, expected):
    if not expected:
        with pytest.raises(ProfileIdentityError, match="required"):
            normalize_owner_id(raw)
        with pytest.raises(PaperProfileError, match="PAPER_PROFILE_ACCOUNT_REQUIRED"):
            paper_owner(raw)
        with pytest.raises(FormatProfileError, match="WPS_FORMAT_PROFILE_ACCOUNT_REQUIRED"):
            wps_owner(raw)
        return
    assert normalize_owner_id(raw) == expected
    assert paper_owner(raw) == expected
    assert wps_owner(raw) == expected


@pytest.mark.parametrize("value,expected", [
    ("  我的   方案\tA\n", ("我的 方案 A", "我的 方案 a")),
    ("Straße", ("Straße", "strasse")),
    ("样式" * 40, ("样式" * 40, "样式" * 40)),
])
def test_profile_name_shared_normalization(value, expected):
    assert normalize_profile_name(value, max_length=MAX_PROFILE_NAME_CHARS) == expected
    assert paper_name(value) == expected
    assert wps_name(value) == expected


@pytest.mark.parametrize("value,reason,paper_code,wps_code", [
    ("\t \n", "required", "PAPER_PROFILE_NAME_REQUIRED", "WPS_FORMAT_PROFILE_NAME_REQUIRED"),
    (None, "required", "PAPER_PROFILE_NAME_REQUIRED", "WPS_FORMAT_PROFILE_NAME_REQUIRED"),
    ("中" * 81, "too_long", "PAPER_PROFILE_NAME_TOO_LONG", "WPS_FORMAT_PROFILE_NAME_TOO_LONG"),
])
def test_name_validation_leaves_domain_errors_unchanged(value, reason, paper_code, wps_code):
    with pytest.raises(ProfileIdentityError, match=reason):
        normalize_profile_name(value, max_length=MAX_PROFILE_NAME_CHARS)
    with pytest.raises(PaperProfileError, match=paper_code):
        paper_name(value)
    with pytest.raises(FormatProfileError, match=wps_code):
        wps_name(value)
