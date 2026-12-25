"""Display-only WPS IP geolocation with optional, offline Chinese city lookup.

Worker city signals and offline IP allocations are estimates, not user GPS.
Never send a client's IP address to an external service from this module.
"""

from __future__ import annotations

from functools import lru_cache
import importlib
import ipaddress
import logging
import os
from pathlib import Path

from docxtool.paths import var_path
from docxtool.document.diagnostics.logging import log_event

_LOGGER = logging.getLogger("docx_tool.wps_server.ip_location")


_COUNTRIES = {
    "CN": "中国", "CHINA": "中国", "PEOPLESREPUBLICOFCHINA": "中国",
    "JP": "日本", "JAPAN": "日本",
    "US": "美国", "UNITEDSTATES": "美国",
    "HK": "中国香港", "HONGKONG": "中国香港",
    "MO": "中国澳门", "MACAO": "中国澳门", "MACAU": "中国澳门",
    "TW": "中国台湾", "TAIWAN": "中国台湾",
    "SG": "新加坡", "SINGAPORE": "新加坡",
    "KR": "韩国", "SOUTHKOREA": "韩国", "KOREA": "韩国",
    "GB": "英国", "UNITEDKINGDOM": "英国",
    "AU": "澳大利亚", "AUSTRALIA": "澳大利亚",
    "CA": "加拿大", "CANADA": "加拿大",
    "DE": "德国", "GERMANY": "德国",
    "FR": "法国", "FRANCE": "法国",
    "IN": "印度", "INDIA": "印度",
    "RU": "俄罗斯", "RUSSIA": "俄罗斯",
    "MY": "马来西亚", "MALAYSIA": "马来西亚",
    "TH": "泰国", "THAILAND": "泰国",
    "VN": "越南", "VIETNAM": "越南",
}

_CN_REGIONS = {
    "BEIJING": "北京市", "TIANJIN": "天津市", "SHANGHAI": "上海市",
    "CHONGQING": "重庆市", "HEBEI": "河北省", "SHANXI": "山西省",
    "LIAONING": "辽宁省", "JILIN": "吉林省", "HEILONGJIANG": "黑龙江省",
    "JIANGSU": "江苏省", "ZHEJIANG": "浙江省", "ANHUI": "安徽省",
    "FUJIAN": "福建省", "JIANGXI": "江西省", "SHANDONG": "山东省",
    "HENAN": "河南省", "HUBEI": "湖北省", "HUNAN": "湖南省",
    "GUANGDONG": "广东省", "HAINAN": "海南省", "SICHUAN": "四川省",
    "GUIZHOU": "贵州省", "YUNNAN": "云南省", "SHAANXI": "陕西省",
    "GANSU": "甘肃省", "QINGHAI": "青海省", "TAIWAN": "台湾省",
    "NEIMENGGU": "内蒙古自治区", "INNERMONGOLIA": "内蒙古自治区",
    "GUANGXI": "广西壮族自治区", "XIZANG": "西藏自治区",
    "TIBET": "西藏自治区", "NINGXIA": "宁夏回族自治区",
    "XINJIANG": "新疆维吾尔自治区", "HONGKONG": "香港特别行政区",
    "MACAU": "澳门特别行政区",
}

# Explicit names, not a pinyin-to-Chinese guesser: unrecognized city => unknown.
_CN_CITIES = {
    "BEIJING": "北京市", "TIANJIN": "天津市", "SHANGHAI": "上海市",
    "CHONGQING": "重庆市", "CHENGDU": "成都市", "NEIJIANG": "内江市",
    "ZIGONG": "自贡市", "LUZHOU": "泸州市", "DEYANG": "德阳市",
    "MIANYANG": "绵阳市", "GUANGYUAN": "广元市", "SUINING": "遂宁市",
    "LESHAN": "乐山市", "NANCHONG": "南充市", "YIBIN": "宜宾市",
    "GUANGAN": "广安市", "DAZHOU": "达州市", "YAAN": "雅安市",
    "BAZHONG": "巴中市", "MEISHAN": "眉山市", "ZIYANG": "资阳市",
    "PANZHIHUA": "攀枝花市", "XICHANG": "西昌市",
    "NANNING": "南宁市", "GUILIN": "桂林市", "LIUZHOU": "柳州市",
    "XI'AN": "西安市", "XIAN": "西安市", "XIAIAN": "西安市",
    "SHIJIAZHUANG": "石家庄市", "HEFEI": "合肥市",
    "CHANGCHUN": "长春市", "SHENZHEN": "深圳市",
    "GUANGZHOU": "广州市", "DONGGUAN": "东莞市",
    "FOSHAN": "佛山市", "ZHONGSHAN": "中山市",
    "ZHUHAI": "珠海市", "HUZHOU": "湖州市",
    "HANGZHOU": "杭州市", "NINGBO": "宁波市",
    "WENZHOU": "温州市", "NANJING": "南京市",
    "SUZHOU": "苏州市", "WUXI": "无锡市",
    "WUHAN": "武汉市", "CHANGSHA": "长沙市",
    "ZHENGZHOU": "郑州市", "LUOYANG": "洛阳市",
    "JINAN": "济南市", "QINGDAO": "青岛市",
    "TAIYUAN": "太原市", "DATONG": "大同市",
    "HARBIN": "哈尔滨市", "SHENYANG": "沈阳市",
    "DALIAN": "大连市", "FUZHOU": "福州市",
    "XIAMEN": "厦门市", "NANCHANG": "南昌市",
    "KUNMING": "昆明市", "GUIYANG": "贵阳市",
    "LANZHOU": "兰州市", "XINING": "西宁市",
    "YINCHUAN": "银川市", "URUMQI": "乌鲁木齐市",
    "HAIKOU": "海口市", "SANYA": "三亚市",
    "LASA": "拉萨市", "LHASA": "拉萨市",
    "HOHHOT": "呼和浩特市",
}
_FOREIGN_REGIONS = {"TOKYO": "东京都", "OSAKA": "大阪府", "CALIFORNIA": "加利福尼亚州", "QUEENSLAND": "昆士兰州"}
_FOREIGN_CITIES = {"TOKYO": "东京", "OSAKA": "大阪", "NEWYORK": "纽约", "LOSANGELES": "洛杉矶", "SANFRANCISCO": "旧金山", "SINGAPORE": "新加坡"}


def _key(value: object) -> str:
    return "".join(char for char in str(value or "").upper() if char.isalnum() or char == "'")


def _chinese(value: object) -> str:
    text = str(value or "").strip()
    return text if any("\u4e00" <= char <= "\u9fff" for char in text) else ""


def _canonical_value(value: object, aliases: dict[str, str]) -> str:
    chinese = _chinese(value)
    if chinese:
        return chinese
    return aliases.get(_key(value), "")


def localized_parts(country: object, region: object, city: object) -> list[str]:
    """Return only Chinese locations supported by explicit translations."""
    country_name = _canonical_value(country, _COUNTRIES)
    if not country_name and any((country, region, city)):
        country_name = "国家或地区待核实"
    is_china = country_name in {"中国", "中国香港", "中国澳门", "中国台湾"}
    region_name = _canonical_value(region, _CN_REGIONS if is_china else _FOREIGN_REGIONS)
    city_name = _canonical_value(city, _CN_CITIES if is_china else _FOREIGN_CITIES)
    parts = []
    for item in (country_name, region_name, city_name):
        if item and item not in parts:
            parts.append(item)
    if region and not region_name and is_china:
        parts.append("省份待核实")
    if city and not city_name:
        parts.append("城市待核实")
    return parts


@lru_cache(maxsize=4096)
def _lookup_xdb(ip: str, version: int, xdb_path: str) -> tuple[str, str, str] | None:
    """Query a configured local xdb via the official optional py-ip2region API."""
    try:
        util = importlib.import_module("ip2region.util")
        xdb = importlib.import_module("ip2region.searcher")
        searcher = xdb.new_with_file_only(util.IPv4 if version == 4 else util.IPv6, xdb_path)
        try:
            result = searcher.search(ip)
        finally:
            searcher.close()
        fields = str(result or "").split("|")
        if len(fields) < 3 or fields[0] in ("", "0"):
            return None
        return (fields[0], "" if fields[1] == "0" else fields[1], "" if fields[2] == "0" else fields[2])
    except Exception as exc:
        # Optional local data is not allowed to break an authenticated admin page.
        log_event(
            _LOGGER, logging.WARNING, "wps.ip_location.offline_lookup.failed",
            "已配置的离线 IP 库查询失败，继续使用既有归属地信息；请检查本地数据与查询组件",
            module="web", component="wps_server",
            fields={"stage": "offline_ip_lookup"}, error=exc,
        )
        return None


def _xdb_path(version: int) -> str:
    """Prefer explicit backend override, otherwise the persistent local data folder."""
    if version == 4:
        override = "DOCXTOOL_IP2REGION_V4_XDB"
        filename = "ip2region_v4.xdb"
    else:
        override = "DOCXTOOL_IP2REGION_V6_XDB"
        filename = "ip2region_v6.xdb"
    configured = os.environ.get(override, "").strip()
    return configured if configured else str(var_path("ip2region", filename))


def ip_location_label(
    ip: object,
    country: object,
    region: object,
    city: object,
) -> tuple[str, str]:
    """Return Chinese display label and provenance without mutating persisted facts.

    A valid local var/ip2region/ip2region_v4.xdb or ip2region_v6.xdb is
    discovered automatically; DOCXTOOL_IP2REGION_V4_XDB/V6_XDB override it.
    The optional py-ip2region binding is required for actual lookups.
    Missing data never changes city by guess.
    """
    try:
        ip_obj = ipaddress.ip_address(str(ip or "").strip())
    except ValueError:
        ip_obj = None
    if ip_obj is not None and ip_obj.is_global:
        configured = _xdb_path(ip_obj.version)
        if Path(configured).is_file():
            offline = _lookup_xdb(str(ip_obj), ip_obj.version, configured)
            if offline is not None:
                localized = localized_parts(*offline)
                if localized and localized[0] != "国家或地区待核实":
                    return " / ".join(localized), "离线 IP 库估算"
    localized = localized_parts(country, region, city)
    return (" / ".join(localized) if localized else "归属地待核实", "Cloudflare IP 估算" if localized else "定位数据缺失")
