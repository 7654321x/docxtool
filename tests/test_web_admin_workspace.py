from __future__ import annotations

from datetime import datetime, timedelta
import re
from types import SimpleNamespace

from docxtool.web.admin_workspace_page import (
    render_admin_growth_page,
    render_admin_home_page,
    render_admin_web_ip_detail_page,
    render_admin_web_page,
    render_admin_web_task_log_page,
    render_wps_devices_page,
    render_wps_machines_page,
    render_wps_overview_page,
    render_wps_tasks_page,
    render_wps_user_page,
    render_wps_users_page,
)
from docxtool.web.admin_workspace_routes import (
    handle_growth_page,
    handle_web_page,
    ip_compat_target,
    log_compat_target,
    monitor_compat_target,
    task_id_from_query,
    workspace_session_target,
)
from docxtool.web.admin_shell import render_admin_shell, render_pagination, render_trend_chart
from docxtool.web.routing import match_get_route, match_post_route


def _chart_texts(chart: str, class_name: str) -> list[str]:
    return re.findall(rf'<text class="{re.escape(class_name)}"[^>]*>(.*?)</text>', chart)


def _user_page() -> dict:
    return {
        "rows": [
            {
                "id": "wusr_1",
                "username": "User01",
                "status": "active",
                "identity_status": "online",
                "created_at": 1000,
                "last_login_at": 2000,
                "machine_code": "DCT-1234-ABCD-5678-90EF",
                "last_ip_country": "日本",
                "last_ip_region": "东京都",
                "last_ip_city": "东京",
                "last_ip": "203.0.113.9",
                "device_count": 1,
                "online": 1,
                "device_created_at": 1000,
                "last_seen_at": 3000,
                "format_total": 2,
                "format_success": 1,
                "format_failed": 0,
                "format_pending": 1,
                "last_format_at": 3000,
                "app_version": "5.1",
            }
        ],
        "total": 1,
        "page": 1,
        "page_size": 20,
    }


def test_admin_workspace_routes_are_explicit():
    assert match_get_route("/admin").action == "admin_workspace"
    assert match_get_route("/admin/growth").action == "admin_growth"
    assert match_get_route("/admin/web").action == "admin_web"
    assert match_get_route("/admin/web/security").value == "security"
    assert match_get_route("/admin/web/logs").value == "logs"
    assert match_get_route("/admin/wps").action == "admin_wps_overview"
    assert match_get_route("/admin/wps/users").action == "admin_wps_users"
    assert match_get_route("/admin/wps/devices").action == "admin_wps_devices"
    assert match_get_route("/admin/wps/tasks").action == "admin_wps_tasks"
    assert match_get_route("/monitor").action == "monitor"
    assert match_get_route("/ip").action == "ip_detail"
    assert match_get_route("/log/task-1").action == "log"
    user_route = match_get_route("/admin/wps/users/wusr_1")
    assert user_route.action == "admin_wps_user"
    assert user_route.value == "wusr_1"
    assert match_get_route("/admin/wps/users/wusr_1/extra").action == "not_found"
    assert match_post_route("/admin/wps/users/wusr_1/status").action == "admin_wps_user_status"
    assert match_post_route("/admin/wps/users/wusr_1/password").action == "admin_wps_user_password_reset"
    assert match_post_route("/admin/wps/users/wusr_1/notifications").action == "admin_wps_user_notification"
    assert match_post_route("/admin/wps/users/wusr_1/delete").action == "admin_wps_user_delete"
    assert match_post_route("/admin/wps/devices/wdev_1/status").action == "admin_wps_device_status"


def test_workspace_navigation_keeps_web_and_wps_submenus_visible() -> None:
    """两个业务模块的二级菜单应同时显示，仅当前模块高亮对应页面。"""
    page = render_admin_shell(
        title="WPS 排版任务",
        active_module="wps",
        active_page="tasks",
        body="",
        csrf_input="",
    )

    assert page.count('class="secondary-nav-list"') == 3
    assert '<span class="primary-nav-group">系统运维</span>' in page
    assert '<span class="primary-nav-group">网页业务</span>' in page
    assert '<span class="primary-nav-group active">WPS 插件</span>' in page
    assert page.count('href="/admin/wps"') == 1
    assert '<a class="secondary-nav" href="/admin/system">服务器监控</a>' in page
    assert '<a class="secondary-nav" href="/admin/web/runtime">运行设置</a>' in page
    assert '<a class="secondary-nav" href="/admin/web/tasks">排版任务</a>' in page
    assert '<a class="secondary-nav active" href="/admin/wps/tasks" aria-current="page">排版任务</a>' in page
    assert 'href="/admin/growth">访问与设备增长</a>' in page
    assert "/admin/web/logs" not in page
    assert "/admin/wps/devices" not in page


def test_legacy_workspace_targets_keep_only_supported_detail_and_filter_state():
    parsed = SimpleNamespace(query="ignored=1")

    assert monitor_compat_target(
        parsed,
        monitor_query_from=lambda _parsed: {
            "task_q": "report & plan",
            "task_status": "done",
            "recent_page": 2,
            "recent_size": 50,
        },
    ) == "/admin/web/tasks?q=report+%26+plan&status=done&page=2&page_size=50"
    assert ip_compat_target("2001:db8::1") == "/admin/web/security?ip=2001%3Adb8%3A%3A1"
    assert log_compat_target("task-1") == "/admin/web/tasks?task_id=task-1"
    assert task_id_from_query(SimpleNamespace(query="task_id=task-1&next=https%3A%2F%2Fbad.example")) == "task-1"
    assert workspace_session_target(SimpleNamespace(path="/admin", query="range=30d&token=legacy")) == "/admin?range=30d"
    assert workspace_session_target(SimpleNamespace(
        path="/admin/system", query="token=legacy&next=https%3A%2F%2Fbad.example"
    )) == "/admin/system"
    assert workspace_session_target(SimpleNamespace(
        path="/admin/wps/machines", query="q=machine&version=8.0.5&page=2&token=legacy"
    )) == "/admin/wps/machines?q=machine&version=8.0.5&page=2"
    assert workspace_session_target(SimpleNamespace(
        path="/admin/wps/tasks", query="source=legacy&page=2&token=legacy"
    )) == "/admin/wps/tasks?source=legacy&page=2"
    assert workspace_session_target(SimpleNamespace(
        path="/admin/wps/tasks",
        query="source=current&status=failed&date_range=today&page=2&page_size=50&request_id=req-1&drawer=1&token=legacy",
    )) == "/admin/wps/tasks?status=failed&source=current&date_range=today&page=2&page_size=50&request_id=req-1&drawer=1"
    assert workspace_session_target(
        SimpleNamespace(
            path="/admin/wps/users/wusr_1",
            query="tab=security&page=2&token=legacy&next=https%3A%2F%2Fbad.example",
        )
    ) == "/admin/wps/users/wusr_1?tab=security&page=2"
    assert workspace_session_target(
        SimpleNamespace(
            path="/admin/web/tasks",
            query="q=report&status=done&page=2&page_size=50&admin_token=legacy",
        )
    ) == "/admin/web/tasks?q=report&status=done&page=2&page_size=50"


def test_admin_workspace_shell_uses_compact_metrics_growth_and_trend():
    home = render_admin_home_page(
        web_summary={
            "today_total": 4,
            "yesterday_total": 3,
            "today_success_rate": 75,
            "yesterday_success_rate": 70,
            "processing": 2,
            "web_failed_today": 1,
            "failed_today": 2,
        },
        wps_summary={
            "users": 4,
            "online_devices": 1,
            "today_requests": 5,
            "yesterday_requests": 4,
            "today_failed": 1,
            "today_success_rate": 80,
            "yesterday_success_rate": 75,
        },
        growth_summary={"page_views_total": 12, "page_views_today": 2, "page_views_7d": 3, "wps_total": 4, "wps_new": 1},
        trend=[{"date": "2026-09-20", "web_tasks": 2, "wps_tasks": 1, "total_tasks": 3}],
        range_name="7d",
        slow_tasks=[
            {
                "source": "WPS",
                "name": "slow-wps.docx",
                "duration_ms": 9500,
                "status": "success",
                "href": "/admin/wps/tasks?request_id=wps-slow-1",
            },
            {
                "source": "Web",
                "name": "slow-report.docx",
                "duration_ms": 8420,
                "status": "done",
                "href": "/admin/web/tasks?task_id=slow-1",
            }
        ],
        readiness={"ok": True},
        csrf_input='<input name="csrf_token" value="csrf">',
    )

    for href in ("/admin", "/admin/growth", "/admin/web/tasks", "/admin/wps"):
        assert f'href="{href}"' in home
    for label in (
        "今日 Web 排版",
        "Web 成功率",
        "Web 处理中",
        "今日 WPS 排版",
        "WPS 成功率",
        "WPS 失败",
        "匿名访问次数",
        "WPS 机器码登记",
        "最近登记机器",
        "近 7 天 Web / WPS 排版趋势",
        "Web / WPS 慢任务 Top 5",
        "今日存在失败任务",
        "slow-report.docx",
        "slow-wps.docx",
    ):
        assert label in home
    for legacy in ("网页失败任务", "WPS 待回报", "平均耗时"):
        assert legacy not in home
    assert ">4</b><span>今日 Web 排版</span><small>较昨日 +1</small>" in home
    assert "较昨日 +5.0 个百分点" in home
    assert "WPS 本地排版不上传任务" not in home
    assert "今日现行机器码任务" in home
    assert "80.0%" in home
    assert home.count('href="/admin/wps/tasks?source=current&date_range=today"') == 2
    assert 'href="/admin?range=7d"' in home
    assert 'href="/admin?range=30d"' in home
    assert 'href="/admin/web/tasks?task_id=slow-1"' in home
    assert "Web 注册用户" not in home
    assert "WPS 设备身份累计" not in home
    assert 'data-series="web_tasks"' in home
    assert 'data-series="wps_tasks"' in home
    assert 'data-series="total_tasks"' not in home
    assert "合计 <b>" not in home


def test_admin_workspace_merges_current_wps_trend_and_slowest_tasks(monkeypatch):
    from docxtool.wps_server import admin_routes

    today = datetime(2026, 11, 30, 12, 0, 0)
    now = int(today.timestamp())
    yesterday = (today - timedelta(days=1)).date().isoformat()
    today_key = today.date().isoformat()
    captured = {}

    monkeypatch.setattr(
        admin_routes,
        "overview",
        lambda **_kwargs: {
            "users": 3, "online_devices": 1, "requests": 8,
            "today_requests": 3, "today_success": 2, "today_failed": 1,
        },
    )
    monkeypatch.setattr(
        admin_routes,
        "overview_trend",
        lambda **_kwargs: [
            {"date": yesterday, "total": 2, "success": 2, "failed": 0},
            {"date": today_key, "total": 3, "success": 2, "failed": 1},
        ],
    )

    def fake_slow_tasks(**kwargs):
        captured.update(kwargs)
        return {
            "rows": [{
                "request_id": "wps-slow-1",
                "document_name": "slow-wps.docx",
                "duration_ms": 12000,
                "status": "success",
            }]
        }

    monkeypatch.setattr(admin_routes, "list_format_requests", fake_slow_tasks)

    class Handler:
        html = ""

        def _admin_csrf_token(self, _parsed):
            return "csrf"

        def _text(self, html, _mime):
            self.html = html

    handler = Handler()
    rendered = {}
    admin_routes.handle_workspace(
        handler,
        SimpleNamespace(query="range=7d"),
        require_admin=lambda _parsed: True,
        web_stats=lambda _query: {
            "trend": [
                {"date": yesterday, "total": 1, "done": 1, "error": 0},
                {"date": today_key, "total": 2, "done": 1, "error": 1},
            ],
            "recent": [{
                "id": "web-slow-1", "filename": "slow-web.docx",
                "duration_ms": 9000, "status": "done",
            }],
        },
        web_runtime=lambda: {"processing": 2},
        wps_connect=None,
        wps_lock=None,
        now_func=lambda: now,
        growth_data=lambda **_kwargs: {"page_views_total": 10, "page_views_today": 2},
        ready_payload=lambda: {"ok": True},
        csrf_input=lambda _token: "",
        render_page=lambda **kwargs: rendered.update(kwargs) or "<main>ok</main>",
    )

    assert handler.html == "<main>ok</main>"
    assert captured["source"] == "current"
    assert captured["duration_only"] is True
    assert captured["sort"] == "duration_ms"
    assert rendered["trend"][-1] == {
        "date": today_key, "web_tasks": 2, "wps_tasks": 3, "total_tasks": 5,
    }
    assert rendered["wps_summary"]["today_success_rate"] == 200 / 3
    assert rendered["wps_summary"]["today_failed"] == 1
    assert [task["source"] for task in rendered["slow_tasks"]] == ["WPS", "Web"]
    assert rendered["slow_tasks"][0]["href"] == "/admin/wps/tasks?source=current&request_id=wps-slow-1"


def test_admin_shell_uses_one_shared_control_geometry_and_focus_style():
    page = render_admin_shell(
        title="管理工作台",
        active_module="home",
        body='<a class="button table-action">详情</a><button class="drawer-action">操作</button>',
        csrf_input="",
    )

    assert ":root{--admin-control-height:34px;--admin-control-radius:7px" in page
    assert ".button,.drawer-action,.pager a,.tab,.user-detail-link,.table-action{" in page
    assert ".panel-head>.filter-form{" in page
    assert "input:focus-visible" in page and "button:focus-visible" in page
    assert 'class="button table-action"' in page


def test_trend_chart_uses_nice_y_scale_with_headroom_and_numeric_ticks():
    rows = [
        {"date": f"2026-09-{day:02d}", "web": 17 if day == 4 else day % 4}
        for day in range(1, 8)
    ]

    chart = render_trend_chart(rows, (("web", "Web 排版", "#2f73f5"),), aria_label="近 7 天趋势")

    assert _chart_texts(chart, "chart-y-label") == ["0", "5", "10", "15", "20"]
    assert max(int(row["web"]) for row in rows) == 17
    assert int(_chart_texts(chart, "chart-y-label")[-1]) >= max(int(row["web"]) for row in rows)
    assert 'viewBox="0 0 720 232"' in chart


def test_trend_chart_adapts_x_ticks_but_keeps_every_daily_point():
    for day_count, expected_ticks in ((7, 7), (8, 7), (14, 7), (15, 5), (30, 5), (31, 5), (32, 6), (90, 6)):
        first_day = datetime(2026, 1, 1)
        rows = [
            {
                "date": (first_day + timedelta(days=index)).date().isoformat(),
                "web": index % 8,
                "wps": index % 5,
            }
            for index in range(day_count)
        ]
        chart = render_trend_chart(
            rows,
            (("web", "Web 注册", "#2f73f5"), ("wps", "WPS 设备身份", "#19a974")),
            aria_label=f"近 {day_count} 天趋势",
        )
        labels = _chart_texts(chart, "chart-label")

        assert chart.count('class="chart-date-group"') == day_count
        assert chart.count('class="chart-marker"') == day_count * 2
        assert len(labels) == expected_ticks
        assert labels[0] == rows[0]["date"][-5:]
        assert labels[-1] == rows[-1]["date"][-5:]
        label_indexes = [next(index for index, row in enumerate(rows) if row["date"].endswith(label)) for label in labels]
        gaps = [following - current for current, following in zip(label_indexes, label_indexes[1:])]
        assert not gaps or max(gaps) - min(gaps) <= 1
        assert f'data-date="{rows[0]["date"]}"' in chart
        assert f'data-date="{rows[-1]["date"]}"' in chart
        assert chart.count('tabindex="0"') == day_count
        if day_count > 14:
            assert 'data-density="dense"' in chart
            assert 'class="chart-value-label"' not in chart
        else:
            assert 'data-density="sparse"' in chart if day_count <= 7 else 'data-density="medium"' in chart

    shell = render_admin_shell(
        title="增长",
        active_module="growth",
        body=render_trend_chart(
            [{"date": f"2026-09-{day:02d}", "web": day} for day in range(1, 31)],
            (("web", "Web", "#2f73f5"),),
            aria_label="近 30 天趋势",
        ),
        csrf_input="",
    )
    assert '.trend-chart[data-density="dense"] .chart-marker{opacity:0}' in shell
    assert ".chart-date-group:hover .chart-marker,.chart-date-group:focus-visible .chart-marker{opacity:1;r:4.5px;stroke:#fff;stroke-width:1.5}" in shell
    assert ".chart-date-group:hover .chart-tooltip,.chart-date-group:focus .chart-tooltip{display:block}" in shell


def test_trend_chart_tooltip_exposes_all_series_for_mouse_and_keyboard_inspection():
    chart = render_trend_chart(
        [
            {"date": "2026-09-18", "page_views": 6, "wps_new": 9},
            {"date": "2026-09-19", "page_views": 2, "wps_new": 1},
        ],
        (("page_views", "匿名访问", "#2f73f5"), ("wps_new", "WPS 设备身份", "#19a974")),
        aria_label="匿名访问与 WPS 每日趋势",
    )

    assert 'aria-label="09月18日；匿名访问：6；WPS 设备身份：9"' in chart
    assert 'data-date="2026-09-18" data-series="page_views" data-value="6"' in chart
    assert ">09月18日</text>" in chart
    assert ">匿名访问：6</text>" in chart
    assert ">WPS 设备身份：9</text>" in chart
    assert 'class="chart-legend-caption">当前范围合计</span>' in chart
    assert 'class="chart-tooltip" aria-hidden="true"' in chart
    assert 'transform="translate(66.0 ' in chart
    assert 'transform="translate(508.0 ' in chart


def test_trend_chart_all_zero_values_show_a_clear_empty_state_and_real_totals():
    chart = render_trend_chart(
        [{"date": "2026-09-18", "page_views": 0, "wps_new": 0}],
        (("page_views", "匿名访问", "#2f73f5"), ("wps_new", "WPS 新增", "#19a974")),
        aria_label="每日新增趋势",
    )

    assert 'class="chart-empty" role="status">当前时间范围暂无数据</div>' in chart
    assert "匿名访问 <b>0</b>" in chart
    assert "WPS 新增 <b>0</b>" in chart
    assert "<polyline" not in chart
    assert 'class="chart-date-group"' not in chart


def test_wps_user_list_uses_machine_identity_and_hides_full_ip():
    users = render_wps_users_page(
        result=_user_page(),
        filters={"q": "", "status": "", "online": "", "version": "", "page": 1, "page_size": 20},
        csrf_input="",
    )

    assert "机器码" in users
    assert "DCT-1234-ABCD-5678-90EF" in users
    assert "IP 归属地" in users
    assert "日本 / 东京都 / 东京" in users
    assert "搜索机器码" in users
    assert "注册时间" not in users
    assert "最后登录" not in users
    assert "User01" not in users
    assert "203.0.113.9" not in users
    assert 'data-user-drawer-url="/admin/wps/users/wusr_1?drawer=1"' in users
    assert ">详情</a>" in users
    assert 'class="user-detail-link"' in users
    assert 'id="wps-user-drawer-root"' in users
    assert "data-action-menu" not in users
    assert 'action="/admin/wps/users/wusr_1/status"' not in users
    assert "重置密码" not in users
    assert datetime.fromtimestamp(3000).strftime("%Y-%m-%d %H:%M") in users


def test_wps_overview_devices_tasks_and_user_tabs_render_only_real_data():
    overview = render_wps_overview_page(
        summary={"users": 1, "online_devices": 1, "requests": 1, "historical_pending": 0, "success": 1, "failed": 0, "average_duration_ms": 120},
        trend=[{"date": "2026-08-15", "total": 1, "success": 1, "failed": 0}],
        recent=[{"requested_at": 1000, "document_name": "通知.docx", "username": "User01", "machine_code": "DCT-1234-ABCD-5678-90EF", "device_name": "测试电脑", "command": "apply", "status": "success", "duration_ms": 120}],
        csrf_input="",
    )
    devices = render_wps_devices_page(
        result={"rows": [{"user_id": "wusr_1", "username": "User01", "machine_code": "DCT-1234-ABCD-5678-90EF", "last_ip_country": "日本", "last_ip_region": "东京都", "last_ip_city": "东京", "last_ip": "203.0.113.9", "device_name": "测试电脑", "platform": "windows", "app_version": "5.1", "status": "active", "online": 1, "last_seen_at": 1000, "format_total": 1}], "total": 1, "page": 1, "page_size": 20},
        filters={"q": "", "status": "", "online": "", "version": "", "page": 1, "page_size": 20},
        csrf_input="",
    )
    machines = render_wps_machines_page(
        result={"rows": [{
            "machine_code": "DCT-1234-ABCD-5678-90EF",
            "device_name": "测试电脑",
            "platform": "windows",
            "app_version": "8.0.5",
            "first_seen_at": 1000,
            "last_seen_at": 2000,
            "seen_count": 3,
        }], "total": 1, "page": 1, "page_size": 20},
        filters={"q": "DCT", "version": "8.0.5", "page": 1, "page_size": 20},
        csrf_input="",
    )
    tasks = render_wps_tasks_page(
        result={"rows": [{
            "requested_at": 1000, "finished_at": 1200, "request_id": "request-1",
            "document_name": "通知.docx", "username": "User01",
            "machine_code": "DCT-1234-ABCD-5678-90EF", "device_name": "测试电脑",
            "command": "apply", "status": "success", "config_version": "config-1",
            "duration_ms": 120, "paragraph_count": 6, "error_code": "FORMAT_FAILED",
            "app_version": "5.1", "record_source": "legacy",
        }], "total": 1, "page": 1, "page_size": 20},
        filters={"q": "", "status": "", "online": "", "version": "", "source": "legacy", "page": 1, "page_size": 20},
        csrf_input="",
    )
    user = render_wps_user_page(
        detail={"user": {"id": "wusr_1", "username": "User01", "status": "active", "created_at": 1000, "last_login_at": 2000}, "summary": {"device_count": 1, "online_devices": 1, "format_total": 1, "format_success": 1, "format_failed": 0, "format_pending": 0}, "current_device": {"id": "wdev_1", "machine_code": "DCT-1234-ABCD-5678-90EF", "status": "active"}},
        tab="security",
        result=None,
        filters={"page": 1, "page_size": 20},
        csrf_input="",
    )

    assert "现行机器码任务趋势" in overview
    assert "历史账号记录在任务页单独筛选" in overview
    assert "最近 5 条排版" not in overview and "通知.docx" not in overview
    assert "设备身份管理" in overview and "历史未终结请求" in overview
    assert "暂无趋势数据" not in overview
    assert "WPS 排版 <b>1</b>" in overview  # current machine-code request trend
    assert "历史账号设备（只读）" in devices and "测试电脑" not in devices
    assert 'name="version" placeholder="客户端版本" value="8.0.5"' in machines
    assert "DCT-1234-ABCD-5678-90EF" in machines
    assert "WPS 排版任务" in tasks and ">request-1<" in tasks
    assert 'class="button table-action" href="/admin/wps/tasks?source=legacy&amp;sort=requested_at&amp;order=desc&amp;request_id=request-1"' in tasks
    assert "request_id=request-1" in tasks
    assert "请求编号" in tasks and "请求时间" in tasks and "完成时间" in tasks
    assert "机器码" in tasks and "文件名" in tasks and "通知.docx" in tasks
    assert "公文排版" in tasks and "耗时" in tasks and "段落数" in tasks
    assert "错误码" in tasks and "FORMAT_FAILED" in tasks
    assert "来源" in tasks and "历史账号" in tasks
    assert '<option value="legacy" selected>历史账号档案</option>' in tasks
    assert "source=legacy" in tasks
    assert "<th>配置</th>" not in tasks
    assert "config-1" not in tasks
    assert "版本" in tasks and "5.1" in tasks
    assert "WPS 管理写操作尚未启用" in user
    assert 'action="/admin/wps/users/wusr_1/status"' not in user


def test_wps_command_labels_map_to_the_four_admin_display_names():
    labels = render_wps_tasks_page(
        result={
            "rows": [
                {"request_id": f"request-{index}", "requested_at": 1000, "document_name": f"doc-{index}.docx", "machine_code": f"DCT-{index}", "command": command, "status": "success", "duration_ms": 100, "app_version": "5.1"}
                for index, command in enumerate(("preview", "apply", "paper_preview", "paper_apply"), start=1)
            ],
            "total": 4,
            "page": 1,
            "page_size": 20,
        },
        filters={"page": 1, "page_size": 20},
        csrf_input="",
    )

    for label in ("公文预览", "公文排版", "论文预览", "论文排版"):
        assert label in labels
    for request_id in ("request-1", "request-2", "request-3", "request-4"):
        assert f"request_id={request_id}" in labels


def test_wps_user_task_history_and_task_detail_show_only_validated_filename():
    user_tasks = render_wps_user_page(
        detail={
            "user": {"id": "wusr_1", "status": "active"},
            "summary": {},
            "current_device": {"id": "wdev_1", "machine_code": "DCT-1", "status": "active"},
        },
        tab="tasks",
        result={
            "rows": [{"request_id": "request-1", "requested_at": 1000, "document_name": "通知.docx", "command": "paper_apply", "status": "success", "duration_ms": 100}],
            "total": 1,
            "page": 1,
            "page_size": 20,
        },
        filters={"page": 1, "page_size": 20},
        csrf_input="",
    )
    task_detail = render_wps_tasks_page(
        detail={
            "request_id": "request-1",
            "device_name": "桌面电脑",
            "machine_code": "DCT-1",
            "requested_at": 1000,
            "finished_at": 1200,
            "record_source": "legacy",
            "document_name": "通知.docx",
            "command": "paper_apply",
            "status": "success",
            "duration_ms": 100,
            "error_code": "",
            "app_version": "5.1",
        },
        result=None,
        filters={},
        csrf_input="",
        drawer=True,
    )

    assert "通知.docx" not in user_tasks and "通知.docx" in task_detail
    assert "查看该用户排版记录" in user_tasks and "user_id=wusr_1" in user_tasks
    assert "论文排版" not in user_tasks and "论文排版" in task_detail
    assert "桌面电脑" in task_detail and "request-1" in task_detail
    assert "完成时间" in task_detail and "历史账号" in task_detail
    assert "C:\\" not in user_tasks and "C:\\" not in task_detail


def test_wps_task_detail_links_keep_source_and_list_filters():
    filters = {
        "q": "notice",
        "status": "failed",
        "version": "8.0.5",
        "command": "apply",
        "source": "legacy",
        "user_id": "user-1",
        "device_id": "device-1",
        "date_range": "30d",
        "sort": "duration_ms",
        "order": "asc",
        "page": 2,
        "page_size": 50,
    }
    result = {
        "rows": [{"request_id": "request-1", "status": "failed", "record_source": "legacy"}],
        "total": 1,
        "page": 2,
        "page_size": 50,
    }
    listing = render_wps_tasks_page(
        result=result, filters=filters, csrf_input="",
    )
    detail = render_wps_tasks_page(
        detail={
            "request_id": "request-1",
            "requested_at": 1000,
            "finished_at": 1200,
            "record_source": "legacy",
            "status": "failed",
        },
        result=None,
        filters=filters,
        csrf_input="",
        drawer=True,
    )

    list_query = (
        "q=notice&status=failed&version=8.0.5&command=apply&source=legacy"
        "&user_id=user-1&device_id=device-1&date_range=30d&sort=duration_ms"
        "&order=asc&page=2&page_size=50"
    )
    escaped_list_query = list_query.replace("&", "&amp;")
    assert f'href="/admin/wps/tasks?{escaped_list_query}&amp;request_id=request-1"' in listing
    assert (
        f'data-task-drawer-url="/admin/wps/tasks?{escaped_list_query}'
        '&amp;request_id=request-1&amp;drawer=1"'
    ) in listing
    assert f'href="/admin/wps/tasks?{escaped_list_query}"' in detail


def test_wps_phase_b_controls_and_audit_logs_are_visible_only_when_the_gate_is_enabled():
    filters = {"q": "", "status": "", "online": "", "version": "", "page": 1, "page_size": 20}
    detail = {
        "user": {"id": "wusr_1", "username": "User01", "status": "active", "created_at": 1000, "last_login_at": 2000},
        "summary": {},
        "current_device": {
            "id": "wdev_1",
            "machine_code": "DCT-1234-ABCD-5678-90EF",
            "status": "active",
        },
    }
    disabled = render_wps_user_page(
        detail=detail,
        tab="security",
        result=None,
        filters=filters,
        csrf_input='<input name="csrf_token" value="csrf">',
    )
    enabled = render_wps_user_page(
        detail=detail,
        tab="security",
        result=None,
        filters=filters,
        csrf_input='<input name="csrf_token" value="csrf">',
        mutations_enabled=True,
    )
    user_devices = render_wps_user_page(
        detail=detail,
        tab="devices",
        result={"rows": [{"id": "wdev_1", "device_name": "测试电脑", "status": "active", "platform": "windows"}], "total": 1, "page": 1, "page_size": 20},
        filters=filters,
        csrf_input='<input name="csrf_token" value="csrf">',
        mutations_enabled=True,
    )
    users = render_wps_users_page(
        result=_user_page(),
        filters=filters,
        csrf_input='<input name="csrf_token" value="csrf">',
        mutations_enabled=True,
    )
    logs = render_wps_user_page(
        detail=detail,
        tab="logs",
        result=None,
        audit_result={
            "rows": [
                {"created_at": 1000, "event": "wps.admin.device.status.updated", "result": "success", "error_code": "", "actor_type": "session"}
            ],
            "total": 1,
            "page": 1,
            "page_size": 20,
        },
        filters=filters,
        csrf_input="",
    )
    devices = render_wps_devices_page(
        result={"rows": [{"id": "wdev_1", "user_id": "wusr_1", "username": "User01", "device_name": "测试电脑", "platform": "windows", "app_version": "5.1", "status": "active", "online": 1, "last_seen_at": 1000, "format_total": 1}], "total": 1, "page": 1, "page_size": 20},
        filters=filters,
        csrf_input='<input name="csrf_token" value="csrf">',
        mutations_enabled=True,
    )

    assert 'action="/admin/wps/users/wusr_1/status"' not in disabled
    assert 'action="/admin/wps/devices/wdev_1/status"' not in enabled
    assert 'action="/admin/wps/devices/wdev_1/status"' in user_devices
    assert 'action="/admin/wps/users/wusr_1/notifications"' in enabled
    for action in ("/admin/wps/users/wusr_1/status", "/admin/wps/users/wusr_1/password", "/admin/wps/users/wusr_1/delete"):
        assert f'action="{action}"' in enabled
    assert 'action="/admin/wps/devices/wdev_1/status"' not in devices
    assert 'action="/admin/wps/users/wusr_1/status"' not in users
    assert 'data-user-drawer-url="/admin/wps/users/wusr_1?drawer=1"' in users
    assert '<form method="post" action="/admin/wps/users/wusr_1/' not in users
    assert "设备状态已更新" in logs
    assert "密码已重置" not in logs
    assert "session-token" not in logs


def test_wps_user_drawer_uses_only_real_overview_data_and_omits_deferred_cards():
    drawer = render_wps_user_page(
        detail={
            "user": {
                "id": "wusr_1",
                "username": "User01",
                "status": "active",
                "created_at": 1000,
                "last_login_at": 2000,
            },
            "summary": {
                "device_count": 1,
                "online_devices": 1,
                "format_total": 6,
                "format_success": 5,
                "format_failed": 1,
                "format_pending": 0,
                "average_duration_ms": 1540,
            },
            "current_device": {
                "id": "wdev_1",
                "machine_code": "DCT-1234-ABCD-5678-90EF",
                "last_ip": "126.0.0.9",
                "last_ip_country": "日本",
                "last_ip_region": "东京都",
                "last_ip_city": "东京",
                "device_name": "测试电脑",
                "platform": "Windows 11",
                "app_version": "5.4.3",
                "status": "active",
                "online": 1,
                "last_seen_at": 3000,
            },
        },
        tab="overview",
        result=None,
        filters={"page": 1, "page_size": 20},
        csrf_input="",
        drawer=True,
    )

    assert 'data-user-detail-drawer' in drawer
    for label in (
        "DCT-1234-ABCD-5678-90EF",
        "在线",
        "IP归属地",
        "首次使用",
        "最后在线",
        "插件版本",
        "使用概览",
        "5.4.3",
        "1.54 秒",
        "日本 / 东京都 / 东京",
    ):
        assert label in drawer
    assert drawer.count("DCT-1234-ABCD-5678-90EF") == 1
    assert "126.0.0.9" not in drawer
    assert "User01" not in drawer
    assert "账号状态" not in drawer
    assert drawer.count('class="tab') == 3
    assert 'tab=logs' not in drawer and 'tab=security' not in drawer
    for deferred in ("最近任务", "基本信息", "安全风险"):
        assert deferred not in drawer


def test_web_pages_render_task_center_security_and_drawer_links_without_unescaped_input():
    stats = {
        "total": 1,
        "done": 1,
        "error": 0,
        "rate": 100,
        "recent_total": 1,
        "recent_page": 1,
        "recent_pages": 1,
        "recent_size": 20,
        "recent": [{"created_at": "2026-08-15", "id": "task-1", "filename": "<report>.docx", "ip": "203.0.113.7", "client_ip": "", "web_device_id": "device_1234567890", "ip_location": "日本 · 东京都 · 东京", "format_mode": "paper", "status": "done", "doc_type": "NORMAL", "paragraphs": 2, "duration_ms": 1000, "error_code": ""}],
        "query": {"task_q": "<report>", "task_status": "done", "task_format_mode": "paper", "recent_page": 1, "recent_size": 20, "sort": "created_at", "order": "desc", "ip_q": "203.0.113.1", "ip_status": "normal", "ip_sort": "failed", "ip_page": 1, "ip_size": 20, "date_range": "7d"},
        "top_ips": [{"ip": "203.0.113.1", "c": 1, "done": 1, "error": 0, "banned": False, "last": "2026-08-15"}],
        "banned_ips": [],
        "unique_ips": 1,
        "ip_total": 1,
        "ip_page": 1,
        "ip_size": 20,
        "ip_pages": 1,
        "total_mb": 1.0,
        "avg_s": 1.0,
    }
    task_html = render_admin_web_page(section="tasks", stats=stats, query=stats["query"], readiness={"ok": True}, runtime={}, limit={}, csrf_input="")
    security_html = render_admin_web_page(section="security", stats=stats, query=stats["query"], readiness={"ok": True}, runtime={}, limit={}, csrf_input='<input name="csrf_token">')
    drawer_html = render_admin_web_page(section="tasks", stats=stats, query=stats["query"], readiness={"ok": True}, runtime={}, limit={}, csrf_input="")

    assert "&lt;report&gt;.docx" in task_html
    assert "203.0.113.7" in task_html
    assert "device_1234567890" in task_html
    assert "日本 · 东京都 · 东京" in task_html
    assert "IP 归属地" in task_html
    assert task_html.index("IP 地址") < task_html.index("浏览器设备标识") < task_html.index("IP 归属地") < task_html.index("创建时间")
    assert "任务编号、文件名、IP、设备标识或归属地" in task_html
    assert "<report>.docx" not in task_html
    assert 'href="/admin/web/tasks?task_id=task-1"' in task_html
    assert 'data-task-drawer-url="/admin/web/tasks?task_id=task-1&amp;drawer=1"' in task_html
    assert 'class="button table-action" href="/admin/web/tasks?task_id=task-1"' in task_html
    assert "request-1" not in task_html
    assert "日志查询" not in task_html
    assert "sort=created_at" in task_html and "format_mode=paper" in task_html
    assert 'href="/admin/web/security?ip=203.0.113.1"' in security_html
    assert 'action="/ban"' in security_html
    assert 'name="status"' in security_html and "date_range=7d" in security_html
    assert "sort=failed&amp;order=asc" in security_html and "page=1" in security_html
    assert "累计上传" not in security_html and "平均处理" not in security_html
    assert "处理日志" not in drawer_html
    assert task_html.count("<th>") + task_html.count("<th ") == 11
    assert 'name="format_mode"' in task_html and "历史未记录" in task_html


def test_web_blocked_ip_unban_has_one_canonical_form():
    page = render_admin_web_page(
        section="security",
        stats={
            "top_ips": [{"ip": "203.0.113.6", "banned": True, "last": "2026-10-16"}],
            "banned_ips": [{"ip": "203.0.113.6", "reason": "<policy>", "created_at": "2026-10-16"}],
            "ip_size": 20, "ip_page": 1, "ip_total": 1,
        },
        query={}, readiness={"ok": True}, runtime={}, limit={},
        csrf_input='<input name="csrf_token" value="abc">',
    )
    assert page.count('action="/unban"') == 1
    assert 'href="#blocked-ips"' in page and 'id="blocked-ips"' in page
    assert "封禁管理" in page
    assert "&lt;policy&gt;" in page and "<policy>" not in page


def test_workspace_pagination_preserves_supported_filters_and_never_leaks_tokens():
    filters = {"page_size": 20, "q": "<report>", "date_range": "7d", "token": "private-token"}
    pager = render_pagination("/admin/web/tasks", filters, page=2, page_size=20, total=60)
    assert "第 2 / 3 页" in pager
    assert "page=1" in pager and "page=3" in pager
    assert "page_size=20" in pager and "date_range=7d" in pager
    assert "q=%3Creport%3E" in pager and "private-token" not in pager
    first = render_pagination("/admin/web/tasks", filters, page=1, page_size=20, total=60)
    last = render_pagination("/admin/web/tasks", filters, page=3, page_size=20, total=60)
    assert 'aria-disabled="true" tabindex="-1">上一页' in first
    assert 'aria-disabled="true" tabindex="-1">下一页' in last


def test_wps_task_owner_preserves_scoped_identity_through_filters_and_sort(monkeypatch):
    from docxtool.wps_server import admin_routes

    page = render_wps_tasks_page(
        result={"rows": [], "total": 0, "page": 1, "page_size": 20},
        filters={"user_id": "wusr_1", "device_id": "wdev_1", "sort": "paragraph_count", "order": "desc"},
        csrf_input="",
    )
    assert "正在查看指定身份的任务记录" in page
    assert 'name="user_id" value="wusr_1"' in page
    assert 'name="device_id" value="wdev_1"' in page
    assert "user_id=wusr_1" in page and "device_id=wdev_1" in page
    assert workspace_session_target(SimpleNamespace(
        path="/admin/wps/tasks", query="user_id=wusr_1&device_id=wdev_1&admin_token=secret"
    )) == "/admin/wps/tasks?user_id=wusr_1&device_id=wdev_1"

    captured = {}
    def fake_list(**kwargs):
        captured.update(kwargs)
        return {"rows": [], "total": 0, "page": 1, "page_size": 20}
    monkeypatch.setattr(admin_routes, "list_format_requests", fake_list)
    class Handler:
        def __init__(self):
            self.html = ""
        def _admin_csrf_token(self, _parsed):
            return "csrf"
        def _text(self, html, _mime):
            self.html = html
    handler = Handler()
    admin_routes.handle_tasks(
        handler, SimpleNamespace(query="user_id=wusr_1&device_id=wdev_1"),
        require_admin=lambda _parsed: True, wps_connect=None, wps_lock=None,
        csrf_input=lambda token: token, render_page=render_wps_tasks_page,
    )
    assert captured["user_id"] == "wusr_1" and captured["device_id"] == "wdev_1"
    assert "正在查看指定身份的任务记录" in handler.html


def test_runtime_limit_checkbox_has_aligned_shared_control_markup():
    page = render_admin_web_page(
        section="runtime",
        stats={},
        query={},
        readiness={"ok": True},
        runtime={},
        limit={"enabled": True},
        csrf_input="",
    )

    assert '<label class="filter-checkbox">状态<span><input type="checkbox"' in page
    assert "> 启用</span></label>" in page
    assert '<span class="primary-nav-group active">系统运维</span>' in page
    assert '<a class="secondary-nav active" href="/admin/web/runtime" aria-current="page">运行设置</a>' in page


def test_web_task_drawer_contains_template_processing_mode_and_redacted_log():
    drawer = render_admin_web_page(
        section="tasks",
        stats={"query": {}, "recent": []},
        query={},
        readiness={"ok": True},
        runtime={},
        limit={},
        csrf_input="",
        task_detail={
            "id": "task-1",
            "created_at": "2026-09-24 10:00:00",
            "filename": "notice.docx",
            "client_ip": "203.0.113.9",
            "web_device_id": "device_0987654321",
            "ip_location": "日本 · 东京都 · 东京",
            "format_mode": "paper",
            "doc_type": "PAPER",
            "preset_id": "science_general",
            "processing_mode": "smart",
            "status": "done",
            "duration_ms": 1250,
            "paragraphs": 8,
            "error_code": "",
        },
        task_log="[IMPORT] start\n[SEGMENTATION] done\n[RECOGNITION] done\nauthorization=***\n[EXPORT] complete",
        drawer=True,
    )

    assert 'data-admin-drawer-panel' in drawer
    for value in (
        "203.0.113.9",
        "device_0987654321",
        "日本 · 东京都 · 东京",
        "IP 归属地（估算）",
        "science_general",
        "smart",
        "论文排版",
        "处理日志",
        "authorization=***",
        "处理链路",
        "复制诊断",
        "日志已观测",
        "当前日志未观测",
    ):
        assert value in drawer
    assert 'data-copy-target="#web-task-diagnostic-copy"' in drawer
    assert "导入 → 分段 → 识别 → 导出" in drawer
    assert drawer.index("客户端 IP") < drawer.index("浏览器设备标识") < drawer.index("IP 归属地（估算）") < drawer.index("任务编号")
    assert 'href="/admin/web/tasks?task_id=task-1"' in drawer


def test_growth_route_passes_query_to_data_service():
    class FakeHandler:
        def __init__(self):
            self.responses = []

        def _admin_csrf_token(self, _parsed):
            return "csrf"

        def _text(self, body, mime):
            self.responses.append((body, mime))

    handler = FakeHandler()
    captured = {}

    def get_growth_data(**kwargs):
        captured.update(kwargs)
        return {
            "range": "7d",
            "start_date": "2026-09-18",
            "end_date": "2026-09-24",
            "daily": [],
            "page_views_total": 1,
            "page_views_today": 1,
            "page_views_7d": 1,
            "page_views_30d": 1,
            "wps_total": 2,
            "wps_new": 0,
        }

    handle_growth_page(
        handler,
        SimpleNamespace(query="range=7d&start_date=2026-09-18&end_date=2026-09-24&sort=wps_new&order=desc"),
        require_admin=lambda _parsed: True,
        growth_data=get_growth_data,
        csrf_input=lambda token: f"csrf={token}",
        render_page=render_admin_growth_page,
    )

    assert captured == {
        "range_name": "7d",
        "start_date": "2026-09-18",
        "end_date": "2026-09-24",
        "sort": "wps_new",
        "order": "desc",
    }
    assert handler.responses[0][1] == "text/html; charset=utf-8"
    assert "访问与设备增长" in handler.responses[0][0]


def test_growth_route_does_not_read_stats_or_render_before_admin_authorization():
    def unexpected_call(*_args, **_kwargs):
        raise AssertionError("Unauthenticated requests must not access growth data")

    handle_growth_page(
        SimpleNamespace(), SimpleNamespace(query="range=7d"),
        require_admin=lambda _parsed: False,
        growth_data=unexpected_call, csrf_input=unexpected_call, render_page=unexpected_call,
    )


def test_web_ip_and_log_details_use_shared_shell_and_escape_content():
    ip_html = render_admin_web_ip_detail_page(
        ip="203.0.113.1",
        activity=[
            {
                "id": "task-1",
                "created_at": "2026-08-15",
                "filename": "<report>.docx",
                "file_size": 2048,
                "paragraphs": 2,
                "duration_ms": 1200,
                "status": "done",
            }
        ],
        total=2,
        last_hour=1,
        banned=False,
        csrf_input='<input name="csrf_token">',
        readiness={"ok": True},
    )
    log_html = render_admin_web_task_log_page(
        task_id="task-<1>",
        row={"filename": "<report>.docx", "status": "error", "created_at": "2026-08-15", "duration_ms": 2500, "error_code": "DOCX_ERROR"},
        log_text="<secret>",
        readiness={"ok": True},
    )

    assert "一键排版工具管理工作台" in ip_html
    assert 'href="/admin/web/tasks?task_id=task-1"' in ip_html
    assert 'class="button table-action" href="/admin/web/tasks?task_id=task-1"' in ip_html
    assert "&lt;report&gt;.docx" in ip_html
    assert "<report>.docx" not in ip_html
    assert "总任务数" in ip_html and "最近 1 小时" in ip_html
    assert 'action="/ban"' in ip_html
    assert "处理日志：task-&lt;1&gt;" in log_html
    assert "&lt;report&gt;.docx" in log_html and "<report>.docx" not in log_html
    assert "2.5s" in log_html and "DOCX_ERROR" in log_html
    assert "&lt;secret&gt;" in log_html
    assert "<secret>" not in log_html


def test_web_workspace_route_keeps_section_and_filter_ownership_in_one_handler():
    class FakeHandler:
        def __init__(self):
            self.responses = []

        def _admin_csrf_token(self, _parsed):
            return "csrf"

        def _text(self, body, mime):
            self.responses.append((body, mime))

    handler = FakeHandler()
    captured = {}

    def render_page(**kwargs):
        captured.update(kwargs)
        return "rendered"

    handle_web_page(
        handler,
        SimpleNamespace(query="q=report&status=done&page=2&page_size=50"),
        "logs",
        require_admin=lambda _parsed: True,
        monitor_query_from=lambda _parsed: {"recent_page": 1, "recent_size": 20, "ip_page": 1, "ip_size": 20},
        web_stats=lambda query: {"query": query},
        readiness=lambda: {"ok": True},
        runtime=lambda: {"queued": 0},
        limit_settings=lambda: {"enabled": True},
        csrf_input=lambda token: f"csrf={token}",
        render_page=render_page,
    )

    assert handler.responses == [("rendered", "text/html; charset=utf-8")]
    assert captured["section"] == "tasks"
    assert captured["query"]["task_q"] == "report"
    assert captured["query"]["task_status"] == "done"
    assert captured["query"]["recent_page"] == "2"
    assert captured["query"]["recent_size"] == "50"
