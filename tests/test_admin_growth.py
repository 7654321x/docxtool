from __future__ import annotations

from datetime import datetime, timedelta
import sqlite3
import threading

import pytest

from docxtool.web.admin_growth import get_growth_data
from docxtool.web.admin_growth_page import render_admin_growth_page



def test_machine_registry_growth_counts_only_new_registration_events(tmp_path):
    from docxtool.wps_server import database
    from docxtool.wps_server.service import identify_machine

    now = int(datetime(2026, 9, 24, 12).timestamp())
    yesterday = now - 86400
    web_path = tmp_path / "stats.db"
    wps_path = tmp_path / "wps-plugin.db"
    _insert_visits(web_path, [])
    lock = threading.Lock()

    def connect():
        return database.connect(wps_path)

    database.initialize_database(connect, lock)
    with sqlite3.connect(str(wps_path)) as conn:
        conn.execute(
            """INSERT INTO wps_users
               (id,username,username_norm,password_hash,status,created_at,updated_at,last_login_at)
               VALUES ('legacy-user','Legacy','legacy','hash','active',?,?,0)""",
            (yesterday, yesterday),
        )
        conn.execute(
            """INSERT INTO wps_devices
               (id,user_id,fingerprint_hash,machine_code,device_name,platform,app_version,
                status,created_at,last_seen_at)
               VALUES ('legacy-device','legacy-user','','DCT-1111-1111-1111-1111',
                       'Old PC','windows','legacy','active',?,?)""",
            (yesterday, yesterday),
        )
        conn.commit()
    for machine_code in ("DCT-1111-1111-1111-1111", "DCT-2222-2222-2222-2222"):
        identify_machine(
            {"machine_code": machine_code, "device_name": "Registered",
             "platform": "windows", "app_version": "6.0.46"},
            connect_func=connect, sql_lock=lock, now_func=lambda: now,
        )
    data = get_growth_data(
        web_connect=_connect(web_path), web_lock=lock,
        wps_connect=connect, wps_lock=lock,
        range_name="7d", now=now,
    )
    assert data["wps_total"] == 2
    assert data["wps_new"] == 2
    today_count = next(row["wps_new"] for row in data["daily"]
                       if row["date"] == datetime.fromtimestamp(now).date().isoformat())
    assert today_count == 2  # registry-first policy; legacy date is archival

def _connect(path):
    def connect():
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        return conn

    return connect


def _insert_visits(path, rows: list[tuple[str, int]]) -> None:
    """The Web analytics fixture deliberately has no users table."""
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE web_page_visits_daily (date TEXT PRIMARY KEY, views INTEGER NOT NULL DEFAULT 0)")
        conn.executemany("INSERT INTO web_page_visits_daily(date,views) VALUES(?,?)", rows)


def _insert_wps_devices(path, rows: list[tuple[str, str, int]]) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE wps_devices (id TEXT PRIMARY KEY, machine_code TEXT NOT NULL, created_at INTEGER NOT NULL)")
        conn.executemany("INSERT INTO wps_devices(id,machine_code,created_at) VALUES(?,?,?)", rows)
        conn.execute("""CREATE TABLE wps_machine_registry
                        (machine_code TEXT PRIMARY KEY,first_seen_at INTEGER NOT NULL)""")
        conn.executemany(
            "INSERT OR IGNORE INTO wps_machine_registry(machine_code,first_seen_at) VALUES(?,?)",
            [(code, timestamp) for _id, code, timestamp in rows if code],
        )


def test_growth_windows_count_anonymous_visits_without_users_and_keep_wps_separate(tmp_path):
    web_path = tmp_path / "web.db"
    wps_path = tmp_path / "wps.db"
    today = datetime(2026, 9, 24, 12, 0, 0)
    now = int(today.timestamp())
    web_rows = [
        ((today - timedelta(days=days)).date().isoformat(), count)
        for days, count in ((0, 2), (6, 3), (7, 5), (29, 7), (30, 11), (91, 13), (-1, 17))
    ]
    wps_rows = [
        ("wps-today", "DCT-TODAY", int(today.timestamp())),
        ("wps-twenty-nine-days", "DCT-29D", int((today - timedelta(days=29)).timestamp())),
        ("wps-ninety-one-days", "DCT-91D", int((today - timedelta(days=91)).timestamp())),
        ("wps-anonymous", "", int(today.timestamp())),
    ]
    _insert_visits(web_path, web_rows)
    _insert_wps_devices(wps_path, wps_rows)
    locks = threading.Lock()

    def query(range_name: str):
        return get_growth_data(
            web_connect=_connect(web_path),
            web_lock=locks,
            wps_connect=_connect(wps_path),
            wps_lock=locks,
            range_name=range_name,
            now=now,
        )

    seven = query("7d")
    thirty = query("30d")
    ninety = query("90d")

    for data in (seven, thirty, ninety):
        assert (data["page_views_total"], data["page_views_today"], data["page_views_7d"], data["page_views_30d"]) == (58, 2, 5, 17)
        assert "web_total" not in data and "web_new" not in data
        assert data["wps_total"] == 3
        assert all(set(row) == {"date", "page_views", "wps_new"} for row in data["daily"])
    assert (seven["wps_new"], thirty["wps_new"], ninety["wps_new"]) == (1, 2, 2)
    assert len(seven["daily"]) == 7
    assert len(thirty["daily"]) == 30
    assert len(ninety["daily"]) == 90
    assert seven["daily"][-1]["date"] == today.date().isoformat()
    assert [sum(row["page_views"] for row in data["daily"]) for data in (seven, thirty, ninety)] == [5, 17, 28]
    assert seven["daily"][1]["page_views"] == 0
    assert sum(row["wps_new"] for row in seven["daily"]) == 1


@pytest.mark.parametrize("sort", ["web_new", "date; DROP TABLE web_page_visits_daily"])
def test_growth_invalid_sort_falls_back_and_page_never_calls_cross_database_total(tmp_path, sort):
    web_path = tmp_path / "web.db"
    wps_path = tmp_path / "wps.db"
    now = int(datetime(2026, 9, 24, 12).timestamp())
    _insert_visits(web_path, [("2026-09-24", 4)])
    _insert_wps_devices(wps_path, [("wps-1", "DCT-1", now)])
    lock = threading.Lock()
    data = get_growth_data(
        web_connect=_connect(web_path),
        web_lock=lock,
        wps_connect=_connect(wps_path),
        wps_lock=lock,
        range_name="7d",
        sort=sort,
        order="desc; DROP TABLE wps_devices",
        now=now,
    )

    page = render_admin_growth_page(data=data, csrf_input="")

    assert data["sort"] == "date"
    assert data["order"] == "asc"
    assert "今日匿名访问" in page
    assert "WPS 设备身份" in page
    assert "总用户" not in page
    assert "Web 注册用户" not in page and "Web 新增" not in page
    assert all(set(row) == {"date", "page_views", "wps_new"} for row in data["daily"])
    assert data["page_views_total"] == 4


def test_growth_trend_stays_chronological_when_table_sort_is_reversed():
    page = render_admin_growth_page(
        data={
            "range": "7d",
            "start_date": "",
            "end_date": "",
            "sort": "page_views",
            "order": "desc",
            "daily": [
                {"date": "2026-09-24", "page_views": 5, "wps_new": 0},
                {"date": "2026-09-23", "page_views": 1, "wps_new": 0},
            ],
        },
        csrf_input="",
    )

    assert page.index(">09-23</text>") < page.index(">09-24</text>")
    table_body = page.split("<tbody>", 1)[1].split("</tbody>", 1)[0]
    assert table_body.index("2026-09-24") < table_body.index("2026-09-23")


def test_growth_epoch_boundaries_use_partial_device_index(tmp_path):
    from docxtool.web.admin_growth import _query_source

    path = tmp_path / "wps.db"
    midnight = datetime(2026, 9, 24)
    _insert_wps_devices(path, [
        ("before", "BEFORE", int(midnight.timestamp()) - 1),
        ("first", "FIRST", int(midnight.timestamp())),
        ("last", "LAST", int((midnight + timedelta(days=1)).timestamp()) - 1),
        ("after", "AFTER", int((midnight + timedelta(days=1)).timestamp())),
        ("anonymous", "", int(midnight.timestamp())),
    ])
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE INDEX idx_wps_devices_growth_created "
            "ON wps_devices(created_at) WHERE machine_code<>''"
        )
        plan = [
            row[3] for row in conn.execute(
                "EXPLAIN QUERY PLAN SELECT date(created_at,'unixepoch','localtime'),COUNT(*) "
                "FROM wps_devices WHERE machine_code<>'' AND created_at>=? AND created_at<? "
                "GROUP BY date(created_at,'unixepoch','localtime')",
                (int(midnight.timestamp()), int((midnight + timedelta(days=1)).timestamp())),
            )
        ]
    assert any("idx_wps_devices_growth_created" in entry for entry in plan)
    total, dates = _query_source(
        connect=_connect(path), lock=threading.Lock(),
        table="wps_devices", where=" WHERE machine_code<>''",
        start_date="2026-09-24", end_date="2026-09-24",
    )
    assert total == 4
    assert dates == {"2026-09-24": 2}


def test_growth_ranges_keep_daily_chart_points_and_full_detail_table():
    first_day = datetime(2026, 1, 1)
    for day_count, range_name, max_ticks in ((7, "7d", 7), (30, "30d", 5), (90, "90d", 6)):
        daily = [
            {
                "date": (first_day + timedelta(days=index)).date().isoformat(),
                "page_views": index % 5,
                "wps_new": index % 3,
            }
            for index in range(day_count)
        ]
        page = render_admin_growth_page(
            data={"range": range_name, "daily": daily, "sort": "date", "order": "asc"},
            csrf_input="",
        )
        chart = page.split('class="chart-wrap"', 1)[1].split("</svg>", 1)[0]

        assert chart.count('class="chart-date-group"') == day_count
        assert page.count('class="chart-marker"') == day_count * 2
        assert chart.count('class="chart-label"') == max_ticks
        assert page.count("<tr><td>") == day_count
        assert daily[0]["date"] in chart and daily[-1]["date"] in chart
        assert f'匿名访问次数 <b>{sum(row["page_views"] for row in daily)}</b>' in page
        assert f'WPS 设备身份 <b>{sum(row["wps_new"] for row in daily)}</b>' in page
        if day_count > 14:
            assert 'data-density="dense"' in chart
            assert 'class="chart-value-label"' not in chart
        else:
            assert 'class="chart-value-label"' in chart


def test_growth_zero_chart_keeps_all_daily_zero_rows_in_the_detail_table():
    first_day = datetime(2026, 9, 18)
    daily = [
        {"date": (first_day + timedelta(days=index)).date().isoformat(), "page_views": 0, "wps_new": 0}
        for index in range(7)
    ]

    page = render_admin_growth_page(
        data={"range": "7d", "daily": daily, "sort": "date", "order": "asc"},
        csrf_input="",
    )

    assert "当前时间范围暂无数据" in page
    assert 'class="trend-chart"' not in page
    assert page.count("<tr><td>") == 7
    assert page.count("<td>0</td>") == 14


@pytest.mark.parametrize("sort", ["date", "page_views", "wps_new"])
@pytest.mark.parametrize("order", ["asc", "desc"])
def test_growth_custom_dates_and_sort_keep_fixed_visit_totals(tmp_path, sort, order):
    web_path = tmp_path / "web.db"
    wps_path = tmp_path / "wps.db"
    now = int(datetime(2026, 9, 24, 12).timestamp())
    _insert_visits(web_path, [("2026-09-17", 5), ("2026-09-18", 3), ("2026-09-24", 2)])
    _insert_wps_devices(wps_path, [("wps-1", "DCT-1", int(datetime(2026, 9, 18, 12).timestamp()))])
    lock = threading.Lock()

    data = get_growth_data(
        web_connect=_connect(web_path), web_lock=lock,
        wps_connect=_connect(wps_path), wps_lock=lock,
        start_date="2026-09-19", end_date="2026-09-17",
        sort=sort, order=order, now=now,
    )

    assert (data["start_date"], data["end_date"]) == ("2026-09-17", "2026-09-19")
    assert (data["page_views_total"], data["page_views_today"], data["page_views_7d"], data["page_views_30d"]) == (10, 2, 5, 10)
    chronological = [
        {"date": "2026-09-17", "page_views": 5, "wps_new": 0},
        {"date": "2026-09-18", "page_views": 3, "wps_new": 1},
        {"date": "2026-09-19", "page_views": 0, "wps_new": 0},
    ]
    assert data["daily"] == sorted(chronological, key=lambda row: (row[sort], row["date"]), reverse=order == "desc")


def test_growth_empty_databases_show_zero_anonymous_metrics_and_daily_rows(tmp_path):
    web_path = tmp_path / "web.db"
    wps_path = tmp_path / "wps.db"
    _insert_visits(web_path, [])
    _insert_wps_devices(wps_path, [])
    lock = threading.Lock()

    data = get_growth_data(
        web_connect=_connect(web_path), web_lock=lock,
        wps_connect=_connect(wps_path), wps_lock=lock,
        range_name="7d", now=int(datetime(2026, 9, 24, 12).timestamp()),
    )
    page = render_admin_growth_page(data=data, csrf_input="")

    assert all(data[key] == 0 for key in ("page_views_total", "page_views_today", "page_views_7d", "page_views_30d", "wps_total", "wps_new"))
    assert len(data["daily"]) == 7
    for label in ("今日匿名访问", "近 7 日匿名访问", "近 30 日匿名访问", "累计匿名访问", "匿名访问趋势"):
        assert label in page
    assert "当前时间范围暂无数据" in page
    assert 'class="trend-chart"' not in page
    assert page.count("<tr><td>") == 7
