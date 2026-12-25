"""Server-rendered growth dashboard using the shared administrator shell."""

from __future__ import annotations

import html
from collections.abc import Mapping

from .admin_shell import render_admin_shell, render_sort_header, render_trend_chart


def _escape(value: object) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def render_admin_growth_page(*, data: Mapping[str, object], csrf_input: str) -> str:
    daily = [dict(row) for row in data.get("daily", []) if isinstance(row, Mapping)]
    chart_daily = sorted(daily, key=lambda row: str(row.get("date") or ""))
    filters = {
        "range": data.get("range", "30d"),
        "start_date": data.get("start_date", ""),
        "end_date": data.get("end_date", ""),
        "sort": data.get("sort", "date"),
        "order": data.get("order", "asc"),
    }
    summary = (
        ("今日匿名访问", data.get("page_views_today", 0), "次"),
        ("近 7 日匿名访问", data.get("page_views_7d", 0), "次"),
        ("近 30 日匿名访问", data.get("page_views_30d", 0), "次"),
        ("累计匿名访问", data.get("page_views_total", 0), "次"),
        ("WPS 设备身份", data.get("wps_total", 0), "当前累计"),
        ("WPS 新设备身份", data.get("wps_new", 0), "当前范围"),
    )
    cards = "".join(
        f'<div class="metric"><b>{int(value or 0)}</b><span>{_escape(label)} · {_escape(note)}</span></div>'
        for label, value, note in summary
    )
    selected_range = str(data.get("range") or "30d")
    range_links = "".join(
        f'<a class="button{" primary" if key == selected_range else ""}" href="/admin/growth?range={key}">{label}</a>'
        for key, label in (("7d", "7 天"), ("30d", "30 天"), ("90d", "90 天"))
    )
    sortable = {"date": "date", "page_views": "page_views", "wps_new": "wps_new"}
    header = "".join(
        render_sort_header(label, key, path="/admin/growth", filters=filters, sort=str(data.get("sort") or "date"), order=str(data.get("order") or "asc"), sortable_fields=sortable)
        for label, key in (("日期", "date"), ("匿名访问次数", "page_views"), ("WPS 新设备身份", "wps_new"))
    )
    rows = "".join(
        f'<tr><td>{_escape(row.get("date"))}</td><td>{int(row.get("page_views", 0) or 0)}</td><td>{int(row.get("wps_new", 0) or 0)}</td></tr>'
        for row in daily
    ) or '<tr><td colspan="3"><div class="empty">当前时间范围暂无数据</div></td></tr>'
    body = f"""<div class="metric-grid">{cards}</div>
<section class="panel" id="web-visits"><div class="panel-head"><div><h2>匿名访问趋势</h2><p>每次打开或刷新公开网页计 1 次，不按访客去重；从访问统计上线开始记录。</p></div><div class="top-actions">{range_links}</div></div><div class="panel-body"><form class="filter-form" method="get" action="/admin/growth"><input type="hidden" name="range" value="{_escape(selected_range)}"><label>开始日期<input type="date" name="start_date" value="{_escape(data.get('start_date'))}"></label><label>结束日期<input type="date" name="end_date" value="{_escape(data.get('end_date'))}"></label><button class="button primary" type="submit">应用日期范围</button></form></div>{render_trend_chart(chart_daily, (("page_views", "匿名访问次数", "#2f73f5"),), aria_label="每日匿名访问次数")}</section>
<section class="panel"><div class="panel-head"><div><h2>WPS 设备增长趋势</h2><p>按新增设备身份统计。</p></div></div>{render_trend_chart(chart_daily, (("wps_new", "WPS 设备身份", "#19a974"),), aria_label="每日 WPS 新设备身份")}</section>
<section class="panel"><div class="panel-head"><div><h2>每日匿名访问与设备增长明细</h2><p>{_escape(data.get('start_date'))} 至 {_escape(data.get('end_date'))}</p></div></div><div class="table-wrap"><table><thead><tr>{header}</tr></thead><tbody>{rows}</tbody></table></div></section>"""
    return render_admin_shell(
        title="访问与设备增长",
        active_module="growth",
        body=body,
        csrf_input=csrf_input,
        service_status={"web": True, "wps_data": True},
    )
