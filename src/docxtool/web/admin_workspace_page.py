"""Compatibility facade for the split administrator workspace renderers."""

from __future__ import annotations

import html
from collections.abc import Mapping

from .admin_shell import render_admin_shell, render_status_tag, render_trend_chart
from .admin_growth_page import render_admin_growth_page
from .admin_web_pages import (
    render_admin_web_ip_detail_page,
    render_admin_web_page,
    render_admin_web_task_log_page,
)
from .admin_wps_pages import (
    render_wps_devices_page,
    render_wps_machines_page,
    render_wps_overview_page,
    render_wps_tasks_page,
    render_wps_user_page,
    render_wps_users_page,
)


def _escape(value: object) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _count_delta(current: int, previous: int) -> str:
    delta = int(current) - int(previous)
    if delta > 0:
        return f"较昨日 +{delta}"
    if delta < 0:
        return f"较昨日 {delta}"
    return "与昨日持平"


def _rate_delta(current: float, previous: float) -> str:
    delta = float(current) - float(previous)
    if abs(delta) < 0.05:
        return "与昨日持平"
    sign = "+" if delta > 0 else ""
    return f"较昨日 {sign}{delta:.1f} 个百分点"


def _slow_task_status(value: object) -> tuple[str, str]:
    raw = str(value or "")
    if raw in {"done", "success"}:
        return "完成", "good"
    if raw in {"error", "timeout", "failed", "interrupted", "expired"}:
        return "失败", "bad"
    if raw in {"queued", "authorized"}:
        return "等待", "pending"
    if raw == "processing":
        return "处理中", "info"
    return raw or "-", "info"


def _render_slow_tasks(rows: list[Mapping[str, object]], range_name: str) -> str:
    if not rows:
        return '<div class="empty">当前时间范围没有可排行的已耗时任务</div>'
    maximum = max(int(row.get("duration_ms", 0) or 0) for row in rows) or 1
    items = []
    for index, row in enumerate(rows, start=1):
        duration_ms = int(row.get("duration_ms", 0) or 0)
        width = max(6.0, duration_ms * 100 / maximum)
        status, tone = _slow_task_status(row.get("status"))
        items.append(
            '<a class="ranking-row" href="{href}">'
            '<span class="ranking-index">{index:02d}</span>'
            '<span class="ranking-main"><span class="ranking-name">{name}</span>'
            '<span class="ranking-track" aria-hidden="true"><i style="width:{width:.1f}%"></i></span></span>'
            '<span class="ranking-source">{source}</span>'
            '<span class="ranking-duration">{duration:.2f}s</span>{status_tag}</a>'.format(
                href=_escape(row.get("href") or "#"),
                index=index,
                name=_escape(row.get("name") or "未命名任务"),
                width=width,
                source=_escape(row.get("source") or "-"),
                duration=duration_ms / 1000,
                status_tag=render_status_tag(status, tone),
            )
        )
    range_label = "30 天" if range_name == "30d" else "7 天"
    return (
        f'<div class="ranking-caption">按实际处理耗时降序 · 近 {range_label}</div>'
        f'<div class="ranking-list">{"".join(items)}</div>'
    )


def render_admin_home_page(
    *,
    web_summary: dict,
    wps_summary: dict,
    readiness: dict,
    csrf_input: str,
    trend: list[dict] | None = None,
    growth_summary: dict | None = None,
    range_name: str = "7d",
    slow_tasks: list[Mapping[str, object]] | None = None,
) -> str:
    """Render the compact cross-product overview with separately named identities."""
    growth = dict(growth_summary or {})
    selected_range = "30d" if range_name == "30d" else "7d"

    today_tasks = int(web_summary.get("today_total", 0) or 0)
    yesterday_tasks = int(web_summary.get("yesterday_total", 0) or 0)
    today_rate = float(web_summary.get("today_success_rate", 0) or 0)
    yesterday_rate = float(web_summary.get("yesterday_success_rate", 0) or 0)
    web_processing = int(web_summary.get("processing", 0) or 0)
    today_wps_tasks = int(wps_summary.get("today_requests", 0) or 0)
    yesterday_wps_tasks = int(wps_summary.get("yesterday_requests", 0) or 0)
    today_wps_rate = wps_summary.get("today_success_rate")
    yesterday_wps_rate = wps_summary.get("yesterday_success_rate")
    wps_rate_label = "—" if today_wps_rate is None else f"{float(today_wps_rate):.1f}%"
    wps_rate_note = (
        _rate_delta(float(today_wps_rate), float(yesterday_wps_rate))
        if today_wps_rate is not None and yesterday_wps_rate is not None
        else "暂无已完成任务"
    )
    today_wps_failed = int(wps_summary.get("today_failed", 0) or 0)
    wps_total = int(wps_summary.get("users", 0) or 0)
    wps_recent = int(wps_summary.get("online_devices", 0) or 0)

    cards = (
        ("今日 Web 排版", str(today_tasks), _count_delta(today_tasks, yesterday_tasks), "/admin/web/tasks?date_range=today"),
        ("Web 成功率", f"{today_rate:.1f}%", _rate_delta(today_rate, yesterday_rate), "/admin/web/tasks?date_range=today"),
        ("Web 处理中", str(web_processing), "当前任务", "/admin/web/tasks?status=processing"),
        ("今日 WPS 排版", str(today_wps_tasks), _count_delta(today_wps_tasks, yesterday_wps_tasks), "/admin/wps/tasks?source=current&date_range=today"),
        ("WPS 成功率", wps_rate_label, wps_rate_note, "/admin/wps/tasks?source=current&date_range=today"),
        ("WPS 失败", str(today_wps_failed), "今日现行机器码任务", "/admin/wps/tasks?source=current&status=failed&date_range=today"),
        ("匿名访问次数", str(int(growth.get("page_views_total", 0) or 0)), f"今日 {int(growth.get('page_views_today', 0) or 0)} 次", "/admin/growth#web-visits"),
        ("WPS 机器码登记", str(wps_total), "当前累计", "/admin/wps/machines"),
        ("最近登记机器", str(wps_recent), "按最近登记时间统计，不代表在线人数", "/admin/wps/machines"),
    )
    metrics = "".join(
        f'<a class="metric metric-link" href="{href}"><b>{_escape(value)}</b>'
        f'<span>{_escape(label)}</span><small>{_escape(note)}</small></a>'
        for label, value, note, href in cards
    )

    insight_rows = []
    if not bool(readiness.get("ok")):
        insight_rows.append(
            '<div class="insight-callout bad" role="status"><div><b>运行环境需要检查</b>'
            '<span>数据库、输出目录或运行依赖存在异常，请优先检查服务状态。</span></div>'
            '<a class="button" href="/admin/web/runtime">查看运行设置</a></div>'
        )
    web_failed_today = int(web_summary.get("failed_today", 0) or 0)
    if web_failed_today or today_wps_failed:
        failure_links = []
        if web_failed_today:
            failure_links.append('<a class="button" href="/admin/web/tasks?status=errors&date_range=today">Web 失败任务</a>')
        if today_wps_failed:
            failure_links.append('<a class="button" href="/admin/wps/tasks?source=current&status=failed&date_range=today">WPS 失败任务</a>')
        insight_rows.append(
            '<div class="insight-callout warning" role="status"><div><b>今日存在失败任务</b>'
            f'<span>Web {web_failed_today} 个；WPS {today_wps_failed} 个。</span></div>'
            f'<div class="top-actions">{"".join(failure_links)}</div></div>'
        )
    insights = f'<div class="insight-stack">{"".join(insight_rows)}</div>' if insight_rows else ""

    daily_rows = trend or []
    range_label = "30 天" if selected_range == "30d" else "7 天"
    chart = render_trend_chart(
        daily_rows,
        (("web_tasks", "Web 排版", "#2f73f5"), ("wps_tasks", "WPS 排版", "#19a974")),
        aria_label=f"近 {range_label} Web 与 WPS 排版趋势",
    )
    range_links = "".join(
        f'<a class="button{" primary" if key == selected_range else ""}" href="/admin?range={key}">{label}</a>'
        for key, label in (("7d", "7 天"), ("30d", "30 天"))
    )
    slow_panel = _render_slow_tasks(list(slow_tasks or []), selected_range)

    body = f"""<div class="metric-grid">{metrics}</div>
{insights}
<div class="dashboard-grid">
<section class="panel"><div class="panel-head"><div><h2>近 {range_label} Web / WPS 排版趋势</h2><p>两类业务分别统计；WPS 仅包含现行机器码任务，历史账号档案不参与。</p></div><div class="top-actions">{range_links}</div></div>{chart}</section>
<section class="panel"><div class="panel-head"><div><h2>Web / WPS 慢任务 Top 5</h2><p>按 Web 与现行 WPS 任务的实际处理耗时合并排序。</p></div></div><div class="panel-body">{slow_panel}</div></section>
</div>"""
    return render_admin_shell(
        title="综合概览",
        active_module="home",
        body=body,
        csrf_input=csrf_input,
        service_status={"web": bool(readiness.get("ok")), "wps_data": True},
    )


__all__ = (
    "render_admin_home_page",
    "render_admin_growth_page",
    "render_admin_shell",
    "render_admin_web_ip_detail_page",
    "render_admin_web_page",
    "render_admin_web_task_log_page",
    "render_wps_devices_page",
    "render_wps_machines_page",
    "render_wps_overview_page",
    "render_wps_tasks_page",
    "render_wps_user_page",
    "render_wps_users_page",
)
