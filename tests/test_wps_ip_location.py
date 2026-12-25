"""Chinese WPS admin display for approximate IP allocation geolocation."""

from __future__ import annotations

import logging
import sys
import types

import pytest

from docxtool.wps_server import ip_location
from docxtool.web.admin_wps_pages import render_wps_user_page, render_wps_users_page


@pytest.mark.parametrize(
    ("country", "region", "city", "expected"),
    [
        ("CN", "Sichuan", "Neijiang", "中国 / 四川省 / 内江市"),
        ("CN", "Sichuan", "Chengdu", "中国 / 四川省 / 成都市"),
        ("CN", "Shaanxi", "Xi'an", "中国 / 陕西省 / 西安市"),
        ("CN", "Guangxi", "Nanning", "中国 / 广西壮族自治区 / 南宁市"),
        ("CN", "Shanghai", "Shanghai", "中国 / 上海市"),
        ("CN", "Hebei", "Shijiazhuang", "中国 / 河北省 / 石家庄市"),
        ("CN", "Anhui", "Hefei", "中国 / 安徽省 / 合肥市"),
        ("CN", "Jilin", "Changchun", "中国 / 吉林省 / 长春市"),
        ("CN", "Guangdong", "Shenzhen", "中国 / 广东省 / 深圳市"),
        ("JP", "Tokyo", "Tokyo", "日本 / 东京都 / 东京"),
        ("中国", "四川省", "内江市", "中国 / 四川省 / 内江市"),
        ("CN", "Sichuan", "UnknownRomanizedCity", "中国 / 四川省 / 城市待核实"),
        ("XX", "UnknownRegion", "UnknownCity", "国家或地区待核实 / 城市待核实"),
        ("", "", "", "归属地待核实"),
    ],
)
def test_chinese_ip_geolocation_never_prints_raw_pinyin(country, region, city, expected):
    shown, source = ip_location.ip_location_label("", country, region, city)
    assert shown == expected
    assert source in {"Cloudflare IP 估算", "定位数据缺失"}


def test_offline_source_overrides_cloudflare_chengdu_only_when_ip_db_confirms_neijiang(monkeypatch, tmp_path):
    xdb = tmp_path / "ip2region_v4.xdb"
    xdb.write_bytes(b"example")
    monkeypatch.setenv("DOCXTOOL_IP2REGION_V4_XDB", str(xdb))

    called = []
    def fake_lookup(ip, version, path):
        called.append((ip, version, path))
        return ("中国", "四川省", "内江市")

    monkeypatch.setattr(ip_location, "_lookup_xdb", fake_lookup)
    label, source = ip_location.ip_location_label(
        "8.8.8.8", "CN", "Sichuan", "Chengdu"
    )
    assert label == "中国 / 四川省 / 内江市"
    assert source == "离线 IP 库估算"
    assert called == [("8.8.8.8", 4, str(xdb))]


def test_absent_xdb_does_not_guess_neijiang_or_query_private_ip(monkeypatch, tmp_path):
    xdb = tmp_path / "dummy.xdb"
    xdb.write_bytes(b"example")
    monkeypatch.setenv("DOCXTOOL_IP2REGION_V4_XDB", str(xdb))

    def should_not_call(*_args):
        pytest.fail("offline lookup should not query private IP")

    monkeypatch.setattr(ip_location, "_lookup_xdb", should_not_call)
    label, source = ip_location.ip_location_label(
        "192.168.1.1", "CN", "Sichuan", "Chengdu"
    )
    assert label == "中国 / 四川省 / 成都市"
    assert source == "Cloudflare IP 估算"


@pytest.mark.parametrize(
    ("ip", "version", "filename"),
    [
        ("8.8.8.8", 4, "ip2region_v4.xdb"),
        ("2606:4700:4700::1111", 6, "ip2region_v6.xdb"),
    ],
)
def test_local_ip2region_directory_autodiscovers_both_families(monkeypatch, tmp_path, ip, version, filename):
    monkeypatch.delenv("DOCXTOOL_IP2REGION_V4_XDB", raising=False)
    monkeypatch.delenv("DOCXTOOL_IP2REGION_V6_XDB", raising=False)
    monkeypatch.setattr(ip_location, "var_path", lambda *parts: tmp_path.joinpath(*parts))
    db_file = tmp_path / "ip2region" / filename
    db_file.parent.mkdir()
    db_file.write_bytes(b"sample xdb fixture")
    calls = []

    def fake_lookup(address, family, path):
        calls.append((address, family, path))
        return "中国", "四川省", "内江市"

    monkeypatch.setattr(ip_location, "_lookup_xdb", fake_lookup)
    label, source = ip_location.ip_location_label(ip, "CN", "Sichuan", "Chengdu")
    assert label == "中国 / 四川省 / 内江市"
    assert source == "离线 IP 库估算"
    assert calls == [(ip, version, str(db_file))]


def test_explicit_ip2region_env_path_overrides_local_directory(monkeypatch, tmp_path):
    monkeypatch.setattr(ip_location, "var_path", lambda *parts: tmp_path.joinpath(*parts))
    default_path = tmp_path / "ip2region" / "ip2region_v4.xdb"
    default_path.parent.mkdir()
    default_path.write_bytes(b"original")
    alternative_path = tmp_path / "other" / "custom.xdb"
    alternative_path.parent.mkdir()
    alternative_path.write_bytes(b"other")
    monkeypatch.setenv("DOCXTOOL_IP2REGION_V4_XDB", str(alternative_path))
    calls = []
    monkeypatch.setattr(
        ip_location, "_lookup_xdb", lambda ip, v, path: calls.append(path) or ("中国", "四川省", "内江市")
    )
    label, source = ip_location.ip_location_label("8.8.8.8", "CN", "Sichuan", "Chengdu")
    assert (label, source) == ("中国 / 四川省 / 内江市", "离线 IP 库估算")
    assert calls == [str(alternative_path)]

    # A typo in the explicit override does not silently switch to another database.
    monkeypatch.setenv("DOCXTOOL_IP2REGION_V4_XDB", str(tmp_path / "missing.xdb"))
    label, source = ip_location.ip_location_label("8.8.8.8", "CN", "Sichuan", "Chengdu")
    assert (label, source) == ("中国 / 四川省 / 成都市", "Cloudflare IP 估算")
    assert calls == [str(alternative_path)]


def test_empty_local_ip2region_directory_falls_back_to_cloudflare(monkeypatch, tmp_path):
    monkeypatch.delenv("DOCXTOOL_IP2REGION_V4_XDB", raising=False)
    monkeypatch.setattr(ip_location, "var_path", lambda *parts: tmp_path.joinpath(*parts))
    monkeypatch.setattr(ip_location, "_lookup_xdb", lambda *_: pytest.fail("no xdb available"))
    assert ip_location.ip_location_label("8.8.8.8", "CN", "Sichuan", "Chengdu") == (
        "中国 / 四川省 / 成都市", "Cloudflare IP 估算"
    )


def test_configured_offline_lookup_failure_logs_redacted_evidence(monkeypatch, tmp_path, caplog):
    xdb = tmp_path / "private-location.xdb"
    xdb.touch()
    monkeypatch.setenv("DOCXTOOL_IP2REGION_V4_XDB", str(xdb))
    def fail_import(_name):
        raise ImportError("private module and path")
    monkeypatch.setattr(ip_location.importlib, "import_module", fail_import)
    ip_location._lookup_xdb.cache_clear()
    try:
        with caplog.at_level(logging.DEBUG, logger="docx_tool"):
            assert ip_location.ip_location_label("8.8.8.8", "CN", "Sichuan", "Chengdu") == (
                "中国 / 四川省 / 成都市", "Cloudflare IP 估算"
            )
        record = next(r for r in caplog.records if getattr(r, "event", "") == "wps.ip_location.offline_lookup.failed.diagnostic")
        assert record.exception_chain == "ImportError"
        assert "8.8.8.8" not in caplog.text
        assert "private-location" not in caplog.text
        assert "private module and path" not in caplog.text
    finally:
        ip_location._lookup_xdb.cache_clear()


def test_offline_client_reader_is_optional_and_closes_searcher(monkeypatch):
    class FakeSearcher:
        def __init__(self):
            self.closed = False
        def search(self, ip):
            assert ip == "8.8.4.4"
            return "中国|四川省|内江市|电信|CN"
        def close(self):
            self.closed = True

    searcher = FakeSearcher()
    util = types.ModuleType("ip2region.util")
    util.IPv4, util.IPv6 = 4, 6
    query = types.ModuleType("ip2region.searcher")
    query.new_with_file_only = lambda v, path: searcher
    monkeypatch.setitem(sys.modules, "ip2region.util", util)
    monkeypatch.setitem(sys.modules, "ip2region.searcher", query)
    ip_location._lookup_xdb.cache_clear()
    assert ip_location._lookup_xdb("8.8.4.4", 4, "test.xdb") == ("中国", "四川省", "内江市")
    assert searcher.closed is True
    ip_location._lookup_xdb.cache_clear()


@pytest.mark.parametrize(
    ("version", "example_ip"),
    [
        (4, "113.118.113.77"),
        (6, "240e:3b7:3272:d8d0:db09:c067:8d59:539e"),
    ],
)
def test_official_local_xdb_real_public_example_if_available(version, example_ip):
    """Opt-in integration: use actual official data if locally provisioned, not fixtures."""
    path = ip_location._xdb_path(version)
    if not ip_location.Path(path).is_file():
        pytest.skip("official local xdb not provisioned")
    try:
        import ip2region.util as util
    except ImportError:
        pytest.skip("official Python binding not installed")
    util.verify_from_file(path)
    ip_location._lookup_xdb.cache_clear()
    result = ip_location._lookup_xdb(example_ip, version, path)
    assert result is not None
    assert result[0] == "中国"
    assert result[1] == "广东省"
    assert result[2] == "深圳市"
    display, source = ip_location.ip_location_label(example_ip, "CN", "Sichuan", "Chengdu")
    assert display == "中国 / 广东省 / 深圳市"
    assert source == "离线 IP 库估算"


def test_wps_user_table_and_drawer_display_chinese_ip_geolocation_only():
    row = {
        "id": "wusr_1", "device_id": "wdev_1",
        "machine_code": "DCT-TEST", "last_ip": "203.0.113.9",
        "last_ip_country": "CN", "last_ip_region": "Sichuan", "last_ip_city": "Neijiang",
        "status": "active", "identity_status": "online", "format_total": 1,
        "app_version": "6.0.20",
    }
    page = render_wps_users_page(
        result={"rows": [row], "page": 1, "page_size": 20, "total": 1},
        filters={}, csrf_input="",
    )
    assert "中国 / 四川省 / 内江市" in page
    assert "Sichuan" not in page and "Neijiang" not in page
    assert "IP 归属地（估算）" in page
    assert "Cloudflare IP 估算" in page

    drawer = render_wps_user_page(
        detail={
            "user": {"id": "wusr_1", "status": "active"},
            "current_device": row,
            "summary": {"format_total": 1},
        },
        tab="overview", result=None, filters={}, csrf_input="", drawer=True,
    )
    assert "中国 / 四川省 / 内江市" in drawer
    assert "Sichuan" not in drawer and "Neijiang" not in drawer
