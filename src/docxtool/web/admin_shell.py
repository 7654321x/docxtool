"""Canonical shared shell, navigation, and presentation helpers for admin pages."""

from __future__ import annotations

import html
import math
from collections.abc import Mapping
from urllib.parse import urlencode


ADMIN_NAVIGATION = (
    {"key": "home", "label": "综合概览", "href": "/admin", "children": ()},
    {"key": "growth", "label": "访问与设备增长", "href": "/admin/growth", "children": ()},
    {
        "key": "system",
        "label": "系统运维",
        "href": "/admin/system",
        "children": (
            ("server", "服务器监控", "/admin/system"),
            ("runtime", "运行设置", "/admin/web/runtime"),
        ),
    },
    {
        "key": "web",
        "label": "网页业务",
        "href": "/admin/web/tasks",
        "children": (
            ("tasks", "排版任务", "/admin/web/tasks"),
            ("security", "安全与访问", "/admin/web/security"),
        ),
    },
    {
        "key": "wps",
        "label": "WPS 插件",
        "href": "/admin/wps",
        "children": (
            ("overview", "运行总览", "/admin/wps"),
            ("machines", "设备身份", "/admin/wps/machines"),
            ("tasks", "排版任务", "/admin/wps/tasks"),
        ),
    },
)

_QUERY_KEYS = frozenset(
    {
        "q",
        "ip_q",
        "ip_status",
        "ip_sort",
        "status",
        "page",
        "page_size",
        "sort",
        "order",
        "format_mode",
        "command",
        "version",
        "region",
        "date_range",
        "start_date",
        "end_date",
        "first_seen_range",
        "tab",
        "device_id",
        "user_id",
        "task_id",
        "request_id",
        "source",
        "range",
    }
)


def _navigation_html(active_module: str, active_page: str) -> str:
    """Render the canonical primary and secondary navigation."""
    rendered: list[str] = []
    current_page = ' aria-current="page"'
    for item in ADMIN_NAVIGATION:
        key = item["key"]
        active = key == active_module
        children = item["children"]
        if children:
            rendered.append(
                f'<span class="primary-nav-group{" active" if active else ""}">'
                f'{html.escape(str(item["label"]))}</span>'
            )
            child_html = "".join(
                f'<a class="secondary-nav{" active" if active and child_key == active_page else ""}" '
                f'href="{html.escape(child_href, quote=True)}"'
                f'{current_page if active and child_key == active_page else ""}>'
                f'{html.escape(child_label)}</a>'
                for child_key, child_label, child_href in children
            )
            rendered.append(
                f'<nav class="secondary-nav-list" aria-label="{html.escape(str(item["label"]))}子菜单">'
                f"{child_html}</nav>"
            )
        else:
            rendered.append(
                f'<a class="primary-nav{" active" if active else ""}" '
                f'href="{html.escape(str(item["href"]), quote=True)}"'
                f'{current_page if active else ""}>'
                f'{html.escape(str(item["label"]))}</a>'
            )
    return "".join(rendered)


def _status_html(service_status: Mapping[str, object] | None) -> str:
    """Render only actual, caller-provided service status summaries."""
    labels = (("web", "网页服务", "就绪"), ("wps_data", "WPS 数据库", "可读"))
    pills = []
    values = dict(service_status or {})
    for key, label, success_state in labels:
        if key not in values:
            continue
        available = bool(values[key])
        pills.append(
            f'<span class="service-state{" ready" if available else " problem"}">'
            f'<i aria-hidden="true"></i>{label}{success_state if available else "需检查"}</span>'
        )
    return "".join(pills)


def render_status_tag(label: object, tone: str = "info") -> str:
    """Render an escaped status label using the shared semantic tag styles."""
    allowed = {"good", "bad", "pending", "info"}
    safe_tone = tone if tone in allowed else "info"
    return f'<span class="status-tag {safe_tone}">{html.escape(str(label or "-"))}</span>'


def _query_href(path: str, values: Mapping[str, object]) -> str:
    safe = {
        key: str(value).strip()
        for key, value in values.items()
        if key in _QUERY_KEYS and value is not None and str(value).strip()
    }
    suffix = urlencode(safe)
    return path + (f"?{suffix}" if suffix else "")


def render_pagination(
    path: str,
    filters: Mapping[str, object],
    *,
    page: int,
    page_size: int,
    total: int,
) -> str:
    """Render a shared pager while preserving validated filters and sort state."""
    size = max(1, int(page_size))
    pages = max(1, (max(0, int(total)) + size - 1) // size)
    current = min(max(1, int(page)), pages)
    previous = _query_href(path, {**filters, "page": max(1, current - 1)})
    following = _query_href(path, {**filters, "page": min(pages, current + 1)})
    previous_disabled = ' aria-disabled="true" tabindex="-1"' if current <= 1 else ""
    following_disabled = ' aria-disabled="true" tabindex="-1"' if current >= pages else ""
    return (
        f'<nav class="pager" aria-label="分页"><span>共 {max(0, int(total))} 条，第 {current} / {pages} 页</span>'
        f'<a class="{" disabled" if current <= 1 else ""}" href="{html.escape(previous, quote=True)}"'
        f'{previous_disabled}>上一页</a>'
        f'<a class="{" disabled" if current >= pages else ""}" href="{html.escape(following, quote=True)}"'
        f'{following_disabled}>下一页</a></nav>'
    )


def render_sort_header(
    label: str,
    key: str,
    *,
    path: str,
    filters: Mapping[str, object],
    sort: str,
    order: str,
    sortable_fields: Mapping[str, str],
) -> str:
    """Render a sort control only for a backend-allowlisted field."""
    if key not in sortable_fields:
        return f"<th>{html.escape(label)}</th>"
    current = sort == key
    next_order = "asc" if current and order == "desc" else "desc"
    indicator = "↑" if current and order == "asc" else "↓" if current else "↕"
    aria_sort = "ascending" if current and order == "asc" else "descending" if current else "none"
    href = _query_href(path, {**filters, "sort": key, "order": next_order, "page": 1})
    return (
        f'<th aria-sort="{aria_sort}"><a class="sort-link" href="{html.escape(href, quote=True)}">'
        f'{html.escape(label)} <span aria-hidden="true">{indicator}</span></a></th>'
    )


def render_trend_chart(
    rows: list[Mapping[str, object]],
    series: tuple[tuple[str, str, str], ...],
    *,
    aria_label: str,
) -> str:
    """Render a dependency-free, keyboard-inspectable SVG chart from daily rows."""
    if not rows:
        return '<div class="empty">暂无趋势数据</div>'
    width, height = 720, 232
    left, right, top, bottom = 54, width - 16, 16, height - 38
    count = len(rows)
    values_by_series = tuple(
        (
            key,
            label,
            color,
            tuple(max(0, int(row.get(key, 0) or 0)) for row in rows),
        )
        for key, label, color in series
    )
    totals = tuple(sum(values) for _key, _label, _color, values in values_by_series)
    legend = '<span class="chart-legend-caption">当前范围合计</span>' + "".join(
        f'<span><i style="background:{html.escape(color, quote=True)}" aria-hidden="true"></i>'
        f'{html.escape(label)} <b>{total}</b></span>'
        for (_key, label, color, _values), total in zip(values_by_series, totals)
    )
    if not any(totals):
        return (
            '<div class="chart-empty" role="status">当前时间范围暂无数据</div>'
            f'<div class="chart-legend">{legend}</div>'
        )

    max_value = max(value for _key, _label, _color, values in values_by_series for value in values)
    rough_step = max_value / 4
    magnitude = 10 ** math.floor(math.log10(rough_step))
    scaled_step = rough_step / magnitude
    nice_multiplier = 1 if scaled_step <= 1 else 2 if scaled_step <= 2 else 5 if scaled_step <= 5 else 10
    y_step = max(1, int(round(nice_multiplier * magnitude)))
    y_max = ((max_value + y_step - 1) // y_step) * y_step
    if y_max == max_value:
        y_max += y_step

    if count <= 7:
        tick_limit = count
    elif count <= 14:
        tick_limit = 7
    elif count <= 31:
        tick_limit = 5
    else:
        tick_limit = 6
    tick_indexes = {
        (index * (count - 1) * 2 + tick_limit - 1) // (2 * (tick_limit - 1))
        for index in range(tick_limit)
    } if tick_limit > 1 else {0}

    x_positions = (
        ((left + right) / 2,)
        if count == 1
        else tuple(left + (right - left) * index / (count - 1) for index in range(count))
    )
    point_positions: dict[str, tuple[tuple[float, float], ...]] = {}
    for key, _label, _color, values in values_by_series:
        point_positions[key] = tuple(
            (x_positions[index], bottom - (bottom - top) * value / y_max)
            for index, value in enumerate(values)
        )

    chart_parts = []
    for tick in range(0, y_max + 1, y_step):
        y = bottom - (bottom - top) * tick / y_max
        chart_parts.append(
            f'<line class="chart-grid" x1="{left}" y1="{y:.1f}" x2="{right}" y2="{y:.1f}"/>'
            f'<text class="chart-y-label" x="{left - 9}" y="{y + 3.5:.1f}" text-anchor="end">{tick}</text>'
        )

    for key, _label, color, _values in values_by_series:
        points = " ".join(f"{x:.1f},{y:.1f}" for x, y in point_positions[key])
        chart_parts.append(
            f'<polyline class="chart-line" fill="none" stroke="{html.escape(color, quote=True)}" '
            f'stroke-width="2.3" points="{points}"/>'
        )

    density = "sparse" if count <= 7 else "medium" if count <= 14 else "dense"
    marker_radius = 3.2 if count <= 7 else 2.2 if count <= 14 else 2
    date_groups = []
    for index, row in enumerate(rows):
        raw_date = str(row.get("date") or "")
        safe_date = html.escape(raw_date, quote=True)
        date_label = html.escape(raw_date[-5:])
        accessible_date = (
            f"{raw_date[5:7]}月{raw_date[8:10]}日"
            if len(raw_date) >= 10 and raw_date[4:5] == "-"
            else raw_date
        )
        x = x_positions[index]
        cell_left = left if index == 0 else (x_positions[index - 1] + x) / 2
        cell_right = right if index == count - 1 else (x + x_positions[index + 1]) / 2
        row_values = [values[index] for _key, _label, _color, values in values_by_series]
        descriptions = "；".join(
            f"{label}：{value}"
            for (_key, label, _color, _values), value in zip(values_by_series, row_values)
        )
        aria_label_for_date = html.escape(f"{accessible_date}；{descriptions}", quote=True)
        group = [
            f'<g class="chart-date-group" data-date="{safe_date}" tabindex="0" role="group" '
            f'aria-label="{aria_label_for_date}">',
            f'<rect class="chart-hit-area" x="{cell_left:.1f}" y="{top}" width="{max(1, cell_right - cell_left):.1f}" height="{bottom - top}"/>',
            f'<line class="chart-focus-guide" x1="{x:.1f}" y1="{top}" x2="{x:.1f}" y2="{bottom}"/>',
        ]
        for series_index, (key, _label, color, values) in enumerate(values_by_series):
            value = values[index]
            point_x, point_y = point_positions[key][index]
            group.append(
                f'<circle class="chart-marker" data-date="{safe_date}" data-series="{html.escape(key, quote=True)}" '
                f'data-value="{value}" cx="{point_x:.1f}" cy="{point_y:.1f}" r="{marker_radius}" '
                f'fill="{html.escape(color, quote=True)}"/>'
            )
            if count <= 7 and value:
                same_level = sum(
                    1 for prior in row_values[:series_index] if abs(prior - value) <= max(1, y_step // 3)
                )
                label_y = point_y - 10 - same_level * 11
                if label_y < top + 9:
                    label_y = min(bottom - 5, point_y + 17 + same_level * 11)
                label_x = point_x + 6 if point_x < right - 48 else point_x - 6
                anchor = "start" if point_x < right - 48 else "end"
                group.append(
                    f'<text class="chart-value-label" x="{label_x:.1f}" y="{label_y:.1f}" '
                    f'text-anchor="{anchor}">{value}</text>'
                )

        tooltip_width = 184
        tooltip_height = 28 + 17 * len(values_by_series)
        tooltip_x = x + 12 if x <= (left + right) / 2 else x - tooltip_width - 12
        tooltip_x = min(width - tooltip_width - 4, max(4, tooltip_x))
        topmost_point = min((point_positions[key][index][1] for key, *_rest in values_by_series), default=bottom)
        tooltip_y = topmost_point - tooltip_height - 9 if topmost_point > top + tooltip_height + 9 else topmost_point + 9
        tooltip_y = min(bottom - tooltip_height - 2, max(top + 2, tooltip_y))
        group.extend(
            (
                f'<g class="chart-tooltip" aria-hidden="true" transform="translate({tooltip_x:.1f} {tooltip_y:.1f})">',
                f'<rect class="chart-tooltip-bg" width="{tooltip_width}" height="{tooltip_height}" rx="8"/>',
                f'<text class="chart-tooltip-date" x="10" y="18">{html.escape(accessible_date)}</text>',
            )
        )
        for series_index, ((_key, label, color, _values), value) in enumerate(zip(values_by_series, row_values)):
            group.extend(
                (
                    f'<circle cx="12" cy="{35 + series_index * 17}" r="3" fill="{html.escape(color, quote=True)}"/>',
                    f'<text class="chart-tooltip-text" x="21" y="{39 + series_index * 17}">'
                    f'{html.escape(label)}：{value}</text>',
                )
            )
        group.append("</g></g>")
        date_groups.append("".join(group))

    x_labels = []
    for index in sorted(tick_indexes):
        x = x_positions[index]
        date_label = html.escape(str(rows[index].get("date") or "")[-5:])
        anchor = "start" if index == 0 else "end" if index == count - 1 else "middle"
        x_labels.append(
            f'<text class="chart-label" x="{x:.1f}" y="{height - 8}" text-anchor="{anchor}">{date_label}</text>'
        )
    return (
        f'<div class="chart-wrap"><svg class="trend-chart" data-density="{density}" viewBox="0 0 {width} {height}" '
        f'role="group" aria-label="{html.escape(aria_label, quote=True)}">'
        f'{"".join(chart_parts)}{"".join(date_groups)}{"".join(x_labels)}</svg></div>'
        f'<div class="chart-legend">{legend}</div>'
    )


_SHELL_CSS = r"""
:root{color-scheme:light;--bg:#f5f7fa;--sidebar:#fff;--panel:#fff;--panel-soft:#f8fafc;--line:#e4e9f0;--text:#172033;--muted:#667085;--primary:#2f73f5;--primary-soft:#edf4ff;--green:#16845d;--green-soft:#e9f7f0;--red:#c93535;--red-soft:#fff0ef;--amber:#a96508;--amber-soft:#fff5df;--blue:#2f73f5}
*{box-sizing:border-box}html{min-width:320px;background:var(--bg)}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.5 "Microsoft YaHei","Noto Sans CJK SC",Arial,sans-serif}a{color:inherit;text-decoration:none}button,input,select,textarea{font:inherit}button{cursor:pointer}.workspace{display:grid;grid-template-columns:216px minmax(0,1fr);min-height:100vh}.sidebar{position:sticky;top:0;align-self:start;height:100vh;overflow:auto;padding:23px 15px;border-right:1px solid var(--line);background:var(--sidebar)}.brand{display:block;padding:0 9px 19px;border-bottom:1px solid var(--line);font-size:16px;font-weight:750;letter-spacing:.01em}.brand small{display:block;color:var(--muted);font-size:11px;font-weight:450;margin-top:4px}.primary-nav-list{display:grid;gap:4px;margin-top:17px}.primary-nav,.secondary-nav{display:block;border:1px solid transparent;color:#475467;border-radius:8px;transition:background-color .16s,border-color .16s,color .16s}.primary-nav{padding:9px 10px;font-weight:650}.primary-nav:hover,.primary-nav.active{background:var(--primary-soft);border-color:#d8e6ff;color:#1d56c7}.secondary-nav-list{display:grid;gap:2px;margin:2px 0 9px 12px;padding-left:10px;border-left:1px solid var(--line)}.secondary-nav{padding:6px 9px;font-size:12px}.secondary-nav:hover,.secondary-nav.active{background:#f4f7fc;color:#1d56c7}.main{width:100%;max-width:1600px;min-width:0;margin:0 auto;padding:22px 28px 36px}.topbar{display:flex;align-items:center;justify-content:space-between;gap:18px;padding-bottom:17px;border-bottom:1px solid var(--line)}.title-kicker{color:#718096;font-size:10px;letter-spacing:.12em;margin-bottom:4px}h1{margin:0;font-size:23px;line-height:1.3;letter-spacing:.005em}.top-actions{display:flex;align-items:center;justify-content:flex-end;gap:7px;flex-wrap:wrap}.service-state{display:inline-flex;align-items:center;gap:6px;padding:5px 8px;border:1px solid #d7eee2;border-radius:999px;background:#f1faf5;color:#21784f;font-size:11px}.service-state i{width:6px;height:6px;border-radius:50%;background:var(--green)}.service-state.problem{border-color:#f4d5d3;background:#fff5f4;color:#ad302e}.service-state.problem i{background:var(--red)}.button{display:inline-flex;align-items:center;justify-content:center;min-height:34px;padding:0 11px;border:1px solid #d6dde7;border-radius:7px;background:#fff;color:#344054;font-size:12px;transition:background-color .16s,border-color .16s,color .16s}.button:hover{border-color:#a9c5fb;background:#f8fbff;color:#1d56c7}.button.primary{border-color:var(--primary);background:var(--primary);color:#fff}.button.primary:hover{border-color:#1e5fdb;background:#1e5fdb}.button.danger{border-color:#efc4c1;background:#fff;color:#ad302e}.button.danger:hover{border-color:#d9918c;background:var(--red-soft)}form{margin:0}.metric-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(155px,1fr));gap:10px;margin-top:17px}.metric{display:block;min-width:0;padding:13px 14px;border:1px solid var(--line);border-radius:10px;background:var(--panel);box-shadow:0 1px 2px rgba(16,24,40,.03)}.metric-link{transition:border-color .16s,box-shadow .16s}.metric-link:hover{border-color:#b8cdf7;box-shadow:0 3px 12px rgba(36,79,150,.08)}.metric b{display:block;color:#1d2939;font-size:23px;line-height:1.2;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.metric.good b{color:var(--green)}.metric.bad b{color:var(--red)}.metric span{display:block;color:var(--muted);font-size:11px;margin-top:6px}.panel{min-width:0;margin-top:15px;border:1px solid var(--line);border-radius:10px;background:var(--panel);box-shadow:0 1px 2px rgba(16,24,40,.025);overflow:hidden}.panel-head{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;padding:13px 15px;border-bottom:1px solid var(--line)}.panel-head h2,.panel-head h3{margin:0;font-size:14px;font-weight:700}.panel-head p{margin:3px 0 0;color:var(--muted);font-size:11px;line-height:1.55}.panel-body{padding:14px 15px}.muted,.hint{color:var(--muted);font-size:12px;line-height:1.6}.hint{margin:0}.table-wrap{width:100%;min-width:0;overflow-x:auto}table{width:100%;min-width:0;border-collapse:collapse;table-layout:auto}th{padding:9px 9px;background:#f8fafc;color:#667085;text-align:left;font-size:10px;font-weight:650;letter-spacing:.025em;white-space:nowrap}td{padding:9px;border-top:1px solid #edf0f4;color:#344054;font-size:11px;vertical-align:middle}tbody tr:hover td{background:#f9fbff}.cell-nowrap{white-space:nowrap}.cell-file{max-width:250px;overflow-wrap:anywhere}.sort-link{display:inline-flex;align-items:center;gap:4px;color:inherit}.sort-link:hover{color:#1d56c7}.sort-link span{color:#98a2b3;font-size:12px}.ok{color:var(--green)}.bad{color:var(--red)}.status-tag{display:inline-flex;align-items:center;min-height:21px;padding:2px 7px;border-radius:999px;font-size:10px;font-weight:650;white-space:nowrap}.status-tag.good{background:var(--green-soft);color:#16714e}.status-tag.bad{background:var(--red-soft);color:#b42318}.status-tag.pending{background:var(--amber-soft);color:#925900}.status-tag.info{background:#edf2f8;color:#475467}.filter-form{display:flex;align-items:flex-end;gap:8px;flex-wrap:wrap}.filter-form label{display:grid;gap:4px;color:#667085;font-size:10px;font-weight:550}.filter-form input,.filter-form select,.mutation-form input,.mutation-form select,.mutation-form textarea,input,select,textarea{max-width:100%}input,select{height:34px;border:1px solid #d0d7e2;border-radius:7px;background:#fff;color:#344054;padding:0 9px}input::placeholder{color:#98a2b3}input:focus,select:focus,textarea:focus{outline:2px solid rgba(47,115,245,.2);outline-offset:1px;border-color:#80a8f5}a:focus-visible,button:focus-visible,input:focus-visible,select:focus-visible,textarea:focus-visible{outline:2px solid rgba(47,115,245,.55);outline-offset:2px}.pager{display:flex;align-items:center;justify-content:flex-end;gap:10px;padding:11px 14px;color:var(--muted);font-size:11px}.pager a{padding:4px 7px;border:1px solid #dce2eb;border-radius:6px;background:#fff;color:#344054}.pager a:hover{border-color:#a9c5fb;color:#1d56c7}.pager .disabled{color:#98a2b3;pointer-events:none}.empty{padding:23px 14px;color:var(--muted);font-size:12px;text-align:center}.tabs{display:flex;gap:5px;flex-wrap:wrap;padding:12px 14px 0}.tab{padding:7px 10px;border:1px solid transparent;border-radius:7px;color:#475467;font-size:12px}.tab:hover,.tab.active{background:var(--primary-soft);border-color:#d9e6ff;color:#1d56c7}.details-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:9px}.details-grid div{min-width:0;padding:10px;border:1px solid var(--line);border-radius:8px;background:var(--panel-soft)}.details-grid span{display:block;color:var(--muted);font-size:10px;margin-bottom:4px}.details-grid b{font-size:12px;overflow-wrap:anywhere}.log-content{margin:0;padding:14px;min-height:220px;max-height:52vh;overflow:auto;background:#f7f8fa;color:#344054;font:11px/1.7 Consolas,"Noto Sans Mono CJK SC",monospace;white-space:pre-wrap;word-break:break-word}.inline-form{display:inline-flex;margin:2px 0}.mutation-stack{display:grid;gap:11px;padding:14px}.mutation-card{padding:13px;border:1px solid var(--line);border-radius:9px;background:#fff}.mutation-card h3{margin:0;font-size:13px}.mutation-card .hint{margin:5px 0 10px}.danger-card{border-color:#efc4c1;background:#fffafa}.mutation-form{display:grid;grid-template-columns:repeat(2,minmax(0,260px));gap:9px;align-items:end}.mutation-form label{display:grid;gap:4px;color:#667085;font-size:11px}.mutation-form textarea{min-height:80px;resize:vertical;border:1px solid #d0d7e2;border-radius:7px;background:#fff;color:var(--text);padding:8px 9px}.notification-form .notification-body{grid-column:1/-1;max-width:529px}.mutation-form .button{justify-self:start}.user-drawer-open,.admin-drawer-open{overflow:hidden}.user-detail-link{color:var(--blue);font-weight:650}.user-detail-link:hover{color:#1d56c7;text-decoration:underline}.user-drawer-overlay,.admin-drawer-overlay{position:fixed;inset:0;z-index:30;display:flex;justify-content:flex-end;background:rgba(16,24,40,.36)}.user-detail-drawer,.admin-detail-drawer{width:min(48vw,820px);min-width:min(520px,100vw);height:100dvh;display:flex;flex-direction:column;overflow:hidden;border-left:1px solid var(--line);background:#fff;box-shadow:-16px 0 40px rgba(16,24,40,.16);outline:0}.user-drawer-header,.admin-drawer-header{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:14px 16px;border-bottom:1px solid var(--line);background:#fff}.user-drawer-header h2,.admin-drawer-header h2{margin:0;font-size:15px}.user-drawer-close,.admin-drawer-close{display:grid;place-items:center;width:34px;height:34px;border:1px solid var(--line);border-radius:7px;background:#fff;color:#475467;font-size:20px;line-height:1}.user-drawer-close:hover,.admin-drawer-close:hover{border-color:#a9c5fb;color:#1d56c7}.user-drawer-scroll,.admin-drawer-scroll{min-height:0;overflow:auto;padding:13px 15px 22px}.user-summary{padding:13px;border:1px solid var(--line);border-radius:9px;background:#fff}.user-summary-top{display:flex;align-items:flex-start;justify-content:space-between;gap:12px}.user-identity{display:flex;align-items:center;gap:9px;min-width:0}.user-avatar{display:grid;flex:0 0 auto;place-items:center;width:34px;height:34px;border-radius:50%;background:var(--primary-soft);color:#1d56c7;font-weight:750}.user-identity h3{margin:0;font-size:14px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.user-identity .status-tag{margin-top:4px}.user-summary-meta{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px 12px;margin:12px 0 0}.user-summary-meta div{min-width:0;color:var(--muted);font-size:10px}.user-summary-meta b{display:block;margin-top:2px;color:#344054;font-size:11px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.user-summary-actions{display:flex;justify-content:flex-end;gap:6px;flex-wrap:wrap;margin-top:11px}.drawer-action{display:inline-flex;align-items:center;justify-content:center;min-height:30px;padding:0 9px;border:1px solid #d6dde7;border-radius:6px;background:#fff;color:#344054;font-size:11px}.drawer-action:hover{border-color:#a9c5fb;color:#1d56c7}.drawer-action.danger{border-color:#efc4c1;color:#ad302e}.drawer-tabs{display:flex;gap:3px;overflow:auto;margin:12px -15px 0;padding:0 15px;border-bottom:1px solid var(--line)}.drawer-tabs .tab{flex:0 0 auto;border-radius:7px 7px 0 0}.drawer-content{padding-top:13px}.detail-overview-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:9px}.detail-card{min-width:0;padding:12px;border:1px solid var(--line);border-radius:9px;background:#fff}.detail-card h3{margin:0 0 10px;font-size:12px}.detail-card strong{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:14px}.detail-card .hint{margin-top:3px}.detail-facts{display:grid;gap:7px;margin:10px 0 0}.detail-facts div{display:flex;align-items:baseline;justify-content:space-between;gap:8px;color:var(--muted);font-size:10px}.detail-facts b{min-width:0;color:#344054;font-size:10px;font-weight:600;text-align:right;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.detail-facts .ok{color:var(--green)}.detail-facts .bad{color:var(--red)}.usage-section{margin-top:10px;padding:12px;border:1px solid var(--line);border-radius:9px;background:#fff}.usage-section h3{margin:0 0 9px;font-size:12px}.usage-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:7px}.usage-metric{min-width:0;padding:9px;border-radius:7px;background:var(--panel-soft)}.usage-metric b{display:block;font-size:18px}.usage-metric span{display:block;margin-top:3px;color:var(--muted);font-size:10px}.usage-metric.good b{color:var(--green)}.usage-metric.bad b{color:var(--red)}.drawer-empty{padding:22px 13px;color:var(--muted);font-size:12px;text-align:center}.chart-wrap{min-width:0;padding:12px 15px}.trend-chart{display:block;width:100%;height:auto;max-height:250px}.chart-grid{stroke:#e8edf4;stroke-width:1}.chart-line-web{fill:none;stroke:#2f73f5;stroke-width:2.4}.chart-line-wps{fill:none;stroke:#19a974;stroke-width:2.4}.chart-line-total{fill:none;stroke:#52677f;stroke-width:2.4}.chart-dot-web{fill:#2f73f5}.chart-dot-wps{fill:#19a974}.chart-dot-total{fill:#52677f}.chart-label{fill:#667085;font:10px "Microsoft YaHei","Noto Sans CJK SC",Arial,sans-serif}.chart-legend{display:flex;gap:14px;flex-wrap:wrap;padding:0 15px 12px;color:#667085;font-size:10px}.chart-legend span{display:inline-flex;align-items:center;gap:5px}.chart-legend i{width:8px;height:8px;border-radius:50%;background:#2f73f5}.chart-legend .wps i{background:#19a974}.chart-legend .total i{background:#52677f}
@media(max-width:980px){.workspace{display:block}.sidebar{position:relative;height:auto;max-height:none;overflow:visible;padding:13px 16px;border-right:0;border-bottom:1px solid var(--line)}.brand{padding-bottom:10px;border-bottom:0}.primary-nav-list{display:flex;align-items:center;gap:6px;overflow-x:auto;margin-top:6px}.primary-nav{white-space:nowrap}.secondary-nav-list{display:flex;order:2;width:100%;margin:0;padding:0;border-left:0;overflow-x:auto}.secondary-nav{white-space:nowrap}.main{padding:17px 18px 28px}}
@media(max-width:700px){.main{padding:14px 12px 24px}.topbar{align-items:flex-start;flex-direction:column}.top-actions{justify-content:flex-start}h1{font-size:20px}.metric-grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.metric{padding:11px}.metric b{font-size:20px}.panel-head{display:grid}.filter-form{align-items:stretch}.filter-form label{flex:1 1 135px}.filter-form input,.filter-form select{width:100%}.details-grid,.detail-overview-grid{grid-template-columns:1fr 1fr}.user-summary-meta{grid-template-columns:1fr 1fr}.usage-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.user-detail-drawer,.admin-detail-drawer{width:100%;min-width:0}.user-drawer-scroll,.admin-drawer-scroll{padding:11px}.drawer-tabs{margin-left:-11px;margin-right:-11px;padding-left:11px;padding-right:11px}.user-summary-top{display:block}.user-summary-actions{justify-content:flex-start}.table-wrap{overflow-x:auto}table{min-width:720px}}
@media(max-width:420px){.metric-grid{grid-template-columns:1fr 1fr}.details-grid,.detail-overview-grid{grid-template-columns:1fr}.pager{justify-content:center;flex-wrap:wrap}}
@media(prefers-reduced-motion:reduce){*,*::before,*::after{scroll-behavior:auto!important;transition-duration:.01ms!important;animation-duration:.01ms!important;animation-iteration-count:1!important}}
"""


_SHELL_VISUAL_CSS = r"""
:root{--admin-control-height:34px;--admin-control-radius:7px;--admin-surface-radius:10px}
.button,.drawer-action,.pager a,.tab,.user-detail-link,.table-action{box-sizing:border-box;display:inline-flex;align-items:center;justify-content:center;height:var(--admin-control-height);min-height:var(--admin-control-height);padding:0 12px;border:1px solid #d6dde7;border-radius:var(--admin-control-radius);background:#fff;color:#344054;font-family:inherit;font-size:12px;font-weight:600;line-height:1.2;text-align:center;text-decoration:none;white-space:nowrap;transition:background-color .16s,border-color .16s,color .16s}
.button:hover,.drawer-action:hover,.pager a:hover,.tab:hover,.user-detail-link:hover,.table-action:hover{border-color:#a9c5fb;background:#f8fbff;color:#1d56c7}
.button.primary,.button.primary:hover{border-color:var(--primary);background:var(--primary);color:#fff}
.button.primary:hover{border-color:#1e5fdb;background:#1e5fdb}
.button.danger,.drawer-action.danger{border-color:#efc4c1;background:#fff;color:#ad302e}
.button.danger:hover,.drawer-action.danger:hover{border-color:#d9918c;background:var(--red-soft);color:#ad302e}
.user-detail-link{color:#1d56c7}
.tab{border-color:transparent;background:transparent;color:#475467;font-weight:550}
.tab.active,.tab.active:hover{border-color:#d9e6ff;background:var(--primary-soft);color:#1d56c7}
.drawer-tabs .tab{flex:0 0 auto;border-radius:7px 7px 0 0}
.pager{gap:8px;padding:10px 14px}
.pager a.disabled{border-color:#e3e8ef;background:#f8fafc;color:#98a2b3}
.panel-head{flex-wrap:wrap}
.panel-head>.filter-form{flex:1 1 100%;padding-top:11px;margin:3px 0 0;border-top:1px solid var(--line)}
.filter-form{width:100%;min-width:0;gap:8px;align-items:flex-end}
.filter-form>label{flex:1 1 108px;min-width:108px;gap:5px;color:#596579;font-size:11px;font-weight:600;line-height:1.25}
.filter-form>label input:not([type=checkbox]):not([type=radio]):not([type=hidden]),.filter-form>label select{width:100%;min-width:0}
.filter-form>button,.filter-form>a{flex:0 0 auto}
.panel>.filter-form{padding:11px 14px;border-bottom:1px solid var(--line);background:var(--panel-soft)}
.filter-form .filter-checkbox{display:flex;flex:0 0 auto;align-items:center;gap:8px;min-width:92px;line-height:1.3}
.filter-form .filter-checkbox span{display:inline-flex;align-items:center;gap:6px;white-space:nowrap}
input:not([type=checkbox]):not([type=radio]):not([type=hidden]),select{height:var(--admin-control-height);min-width:0;border-radius:var(--admin-control-radius);font-family:inherit;font-size:12px;line-height:1.2}
input[type=checkbox],input[type=radio]{width:16px;height:16px;min-width:16px;margin:0;padding:0;accent-color:var(--primary);vertical-align:middle;cursor:pointer}
textarea{border-radius:var(--admin-control-radius);font-family:inherit;font-size:12px;line-height:1.45}
input:focus:not(:focus-visible),select:focus:not(:focus-visible),textarea:focus:not(:focus-visible){outline:0}
a:focus-visible,button:focus-visible,input:focus-visible,select:focus-visible,textarea:focus-visible{outline:2px solid rgba(47,115,245,.65);outline-offset:2px}
.user-drawer-close,.admin-drawer-close{box-sizing:border-box;width:var(--admin-control-height);height:var(--admin-control-height);min-height:var(--admin-control-height);border-radius:var(--admin-control-radius)}
.user-drawer-header,.admin-drawer-header{padding:12px 16px}
.user-drawer-scroll,.admin-drawer-scroll{scrollbar-gutter:stable}
.panel,.metric,.details-grid div,.mutation-card,.detail-card,.usage-section,.user-summary{border-radius:var(--admin-surface-radius)}
.panel-head{gap:12px;padding:12px 14px}
.panel-body{padding:14px}
.table-wrap{min-width:0;max-width:100%}
th{padding:10px 9px;font-size:11px;line-height:1.35}
td{padding:7px 9px;color:#344054;font-size:12px;line-height:1.45;vertical-align:middle;font-variant-numeric:tabular-nums}
.metric b{font-variant-numeric:tabular-nums}
.metric small{display:block;margin-top:4px;color:#98a2b3;font-size:10px;line-height:1.35}
.dashboard-grid{display:grid;grid-template-columns:minmax(0,1.55fr) minmax(320px,.8fr);gap:15px;align-items:start}
.dashboard-grid>.panel{height:100%}
.insight-stack{display:grid;gap:8px;margin-top:15px}
.insight-callout{display:flex;align-items:center;justify-content:space-between;gap:14px;padding:11px 13px;border:1px solid #f0d8a7;border-radius:9px;background:#fffaf0;color:#76521b}
.insight-callout.bad{border-color:#efc4c1;background:#fff5f4;color:#9f2d2a}
.insight-callout>div:first-child{display:grid;gap:2px;min-width:0}
.insight-callout b{font-size:12px}
.insight-callout span{font-size:11px;line-height:1.5}
.ranking-caption{margin-bottom:8px;color:#98a2b3;font-size:10px}
.ranking-list{display:grid;gap:4px}
.ranking-row{display:grid;grid-template-columns:26px minmax(0,1fr) auto auto auto;gap:8px;align-items:center;padding:7px 4px;border-radius:7px}
.ranking-row:hover{background:#f8fafc}
.ranking-index{color:#98a2b3;font:10px Consolas,monospace}
.ranking-main{display:grid;gap:5px;min-width:0}
.ranking-name{overflow:hidden;color:#344054;font-size:11px;font-weight:600;text-overflow:ellipsis;white-space:nowrap}
.ranking-track{height:5px;overflow:hidden;border-radius:999px;background:#eef2f6}
.ranking-track i{display:block;height:100%;border-radius:inherit;background:#8eb3fb}
.ranking-source{color:#667085;font-size:10px}
.ranking-duration{color:#1d2939;font-size:11px;font-weight:650;font-variant-numeric:tabular-nums}
.diagnostic-summary{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;margin-bottom:10px}
.diagnostic-summary>div{min-width:0;padding:9px;border:1px solid var(--line);border-radius:8px;background:#fff}
.diagnostic-summary span{display:block;margin-bottom:4px;color:#667085;font-size:10px}
.diagnostic-summary b{font-size:13px;font-variant-numeric:tabular-nums}
.pipeline-timeline{display:grid;gap:0;margin:0;padding:0;list-style:none}
.pipeline-step{position:relative;display:grid;grid-template-columns:18px minmax(0,1fr) auto;gap:9px;align-items:start;padding:7px 0;color:#98a2b3}
.pipeline-step:not(:last-child)::after{content:"";position:absolute;left:6px;top:22px;bottom:-7px;width:1px;background:#e4e9f0}
.pipeline-step i{position:relative;z-index:1;width:13px;height:13px;margin-top:2px;border:2px solid #cbd5e1;border-radius:50%;background:#fff}
.pipeline-step.observed{color:#344054}
.pipeline-step.observed i{border-color:#2f73f5;background:#edf4ff;box-shadow:inset 0 0 0 3px #fff}
.pipeline-step div{display:grid;gap:1px}
.pipeline-step b{font-size:11px}
.pipeline-step span{color:#667085;font-size:10px}
.pipeline-step em{color:#98a2b3;font-size:10px;font-style:normal;white-space:nowrap}
.pipeline-step.observed em{color:#1d56c7}
.diagnostic-copy-source{white-space:pre-wrap}
.table-action{font-weight:600}
.drawer-action{font-size:12px}
.chart-label{font-variant-numeric:tabular-nums}
.chart-grid{stroke:#edf1f6;stroke-width:1}
.chart-y-label,.chart-label{fill:#667085;font:10px "Microsoft YaHei","Noto Sans CJK SC",Arial,sans-serif;font-variant-numeric:tabular-nums}
.chart-date-group{outline:none}
.chart-hit-area{fill:transparent;pointer-events:all;cursor:crosshair}
.chart-focus-guide{display:none;stroke:#cbd5e1;stroke-width:1;stroke-dasharray:3 3;pointer-events:none}
.chart-date-group:hover .chart-focus-guide,.chart-date-group:focus-visible .chart-focus-guide{display:block}
.chart-marker{opacity:1;transition:opacity .12s}
.trend-chart[data-density="dense"] .chart-marker{opacity:0}
.chart-date-group:hover .chart-marker,.chart-date-group:focus-visible .chart-marker{opacity:1;r:4.5px;stroke:#fff;stroke-width:1.5}
.chart-value-label{fill:#344054;font:600 11px "Microsoft YaHei","Noto Sans CJK SC",Arial,sans-serif;paint-order:stroke;stroke:#fff;stroke-width:3px;stroke-linejoin:round;font-variant-numeric:tabular-nums;pointer-events:none}
.chart-tooltip{display:none;pointer-events:none}
.chart-date-group:hover .chart-tooltip,.chart-date-group:focus .chart-tooltip{display:block}
.chart-tooltip-bg{fill:#fff;stroke:#dce3ec;stroke-width:1}
.chart-tooltip-date{fill:#1d2939;font:600 11px "Microsoft YaHei","Noto Sans CJK SC",Arial,sans-serif}
.chart-tooltip-text{fill:#475467;font:10px "Microsoft YaHei","Noto Sans CJK SC",Arial,sans-serif;font-variant-numeric:tabular-nums}
.chart-legend-caption{color:#98a2b3;font-size:10px}
.chart-legend b{color:#344054;font-size:11px;font-variant-numeric:tabular-nums}
.chart-empty{padding:56px 14px;color:#667085;font-size:13px;text-align:center}
@media(max-width:1100px){.dashboard-grid{grid-template-columns:1fr}.dashboard-grid>.panel{height:auto}}
.primary-nav-list>.primary-nav-group{margin-top:9px;padding-top:13px!important;border-top:1px solid var(--line)}
.primary-nav-list>.secondary-nav-list{margin-bottom:5px}
.secondary-nav.active[aria-current=page]{border-color:#d8e6ff;background:var(--primary-soft);color:#1753ba;font-weight:700}
.page-description{margin:6px 0 0;color:var(--muted);font-size:12px;line-height:1.5}
.page-scope{display:flex;gap:10px;align-items:center;justify-content:space-between;padding:10px 14px;background:#f0f6ff;border-bottom:1px solid #d9e7fc;font-size:12px;color:#345a9b}
.page-scope a{color:#1d56c7;text-decoration:underline;text-underline-offset:3px}
.action-strip{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;padding:14px}
.action-strip a{display:grid;gap:5px;min-width:0;padding:14px;border:1px solid var(--line);border-radius:9px;background:var(--panel-soft);transition:border-color .15s,background-color .15s}
.action-strip a:hover,.action-strip a:focus-visible{border-color:#b8cdf7;background:var(--primary-soft)}
.action-strip b{color:var(--text);font-size:13px;font-weight:700}
.action-strip span{color:var(--muted);font-size:11px;line-height:1.5}
@media(max-width:980px){.action-strip{grid-template-columns:1fr}.primary-nav-list>.primary-nav-group{margin:0;padding:8px 3px!important;border-top:0;white-space:nowrap}.primary-nav-list>.secondary-nav-list{order:initial;width:auto;flex:0 0 auto;margin:0 8px 0 0;padding:0 9px 0 0;border-left:0;border-right:1px solid var(--line)}.primary-nav-list>.secondary-nav-list .secondary-nav{flex:0 0 auto}}
@media(max-width:700px){.filter-form{align-items:stretch}.filter-form>label{flex:1 1 125px;min-width:min(125px,100%)}.panel>.filter-form{padding:10px 12px}.panel-head>.filter-form{padding-top:10px}.insight-callout{align-items:flex-start;flex-direction:column}.diagnostic-summary{grid-template-columns:1fr 1fr}.ranking-row{grid-template-columns:24px minmax(0,1fr) auto}.ranking-source,.ranking-row .status-tag{display:none}}
"""


_DRAWER_SCRIPT = r"""
(function(){
  var active=null;
  function focusables(root){return Array.prototype.slice.call(root.querySelectorAll('a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])')).filter(function(item){return !item.hidden;});}
  function close(){if(!active){return;}var current=active;current.root.hidden=true;current.root.innerHTML='';document.body.classList.remove('admin-drawer-open');active=null;if(current.trigger&&current.trigger.focus){current.trigger.focus();}}
  function panel(root){return root.querySelector('[data-admin-drawer-panel], [data-user-detail-drawer], .user-detail-drawer, .admin-detail-drawer');}
  async function open(trigger,url,root){close();active={trigger:trigger,root:root};root.hidden=false;document.body.classList.add('admin-drawer-open');root.innerHTML='<div class="admin-drawer-overlay"><aside class="admin-detail-drawer" role="dialog" aria-modal="true" aria-label="正在加载详情" tabindex="-1"><header class="admin-drawer-header"><h2>正在加载详情</h2></header></aside></div>';var initial=panel(root);if(initial){initial.focus();}
    try{var response=await window.fetch(url,{credentials:'same-origin',headers:{Accept:'text/html'}});if(response.redirected){window.location.assign(response.url);return;}if(!response.ok){throw new Error('DETAIL_LOAD_FAILED');}root.innerHTML=await response.text();var current=panel(root);if(current){current.focus();}}
    catch(error){root.innerHTML='<div class="admin-drawer-overlay"><aside class="admin-detail-drawer" role="dialog" aria-modal="true" aria-label="详情加载失败" tabindex="-1"><header class="admin-drawer-header"><h2>详情加载失败</h2><button type="button" class="button" data-admin-drawer-close>关闭</button></header><p class="drawer-empty">请稍后重试，或打开详情完整页面。</p><p class="drawer-empty"><a data-admin-drawer-fallback>打开完整详情</a></p></aside></div>';var fallback=root.querySelector('[data-admin-drawer-fallback]');if(fallback){fallback.href=trigger.href;}var failed=panel(root);if(failed){failed.focus();}}
  }
  document.addEventListener('click',function(event){var node=event.target;if(!node||!node.closest){return;}var copyButton=node.closest('[data-copy-target]');if(copyButton){event.preventDefault();var target=document.querySelector(copyButton.getAttribute('data-copy-target')||'');if(target&&navigator.clipboard&&navigator.clipboard.writeText){var original=copyButton.textContent;navigator.clipboard.writeText(target.textContent||'').then(function(){copyButton.textContent='已复制';window.setTimeout(function(){copyButton.textContent=original;},1200);});}return;}if(active&&node.closest('[data-admin-drawer-close],[data-user-drawer-close]')){event.preventDefault();close();return;}if(active){var overlay=node.closest('[data-admin-drawer-overlay],[data-user-drawer-overlay],.user-drawer-overlay');if(overlay&&node===overlay){close();return;}}var link=node.closest('[data-admin-drawer-url],[data-user-drawer-url],[data-task-drawer-url]');if(!link||event.defaultPrevented||event.button!==0||event.metaKey||event.ctrlKey||event.shiftKey||event.altKey||link.target==='_blank'){return;}var url=link.getAttribute('data-admin-drawer-url')||link.getAttribute('data-user-drawer-url')||link.getAttribute('data-task-drawer-url');var selector=link.getAttribute('data-drawer-root');var root=selector&&document.querySelector(selector);if(!url||!root){return;}event.preventDefault();open(link,url,root);});
  document.addEventListener('keydown',function(event){if(!active){return;}if(event.key==='Escape'){event.preventDefault();event.stopImmediatePropagation();close();return;}if(event.key!=='Tab'){return;}var current=panel(active.root);if(!current){return;}var items=focusables(current);if(!items.length){event.preventDefault();current.focus();return;}var first=items[0],last=items[items.length-1];if(!current.contains(document.activeElement)){event.preventDefault();(event.shiftKey?last:first).focus();}else if(event.shiftKey&&document.activeElement===first){event.preventDefault();last.focus();}else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus();}});
  document.addEventListener('submit',function(event){var form=event.target;if(form&&form.matches&&form.matches('form[data-confirm]')&&!window.confirm(form.dataset.confirm||'确认执行此操作？')){event.preventDefault();}});
}());
"""


def render_admin_shell(
    *,
    title: str,
    active_module: str,
    active_page: str = "",
    body: str,
    csrf_input: str,
    service_status: Mapping[str, object] | None = None,
    show_title_context: bool = True,
) -> str:
    """Render the canonical light admin shell around trusted page markup."""
    descriptions = {
        ("home", ""): "跨 Web 与 WPS 的运行概况、异常提示和慢任务入口",
        ("growth", ""): "匿名访问与 WPS 设备身份的增长趋势及明细",
        ("web", "tasks"): "网页排版记录、处理链路及诊断日志",
        ("web", "security"): "IP 活动审阅及封禁管理",
        ("web", "runtime"): "Web 服务状态、健康检查和上传限额",
        ("wps", "overview"): "插件运行态势及待处理事项",
        ("wps", "machines"): "按机器码登记设备，不关联历史账号、凭据或私人记录",
        ("wps", "users"): "历史账号只读档案（兼容性保留）",
        ("wps", "tasks"): "插件排版任务、段落数量与耗时诊断",
    }
    description = descriptions.get((active_module, active_page), "") if show_title_context else ""
    kicker = ""
    if show_title_context:
        module_label = {"wps": "WPS PLUGIN", "web": "WEB OPERATIONS"}.get(active_module, "ADMIN WORKSPACE")
        kicker = f'<div class="title-kicker">{module_label}</div>'
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} · 一键排版工具</title><style>{_SHELL_CSS}{_SHELL_VISUAL_CSS}.primary-nav-group{{display:block;padding:9px 10px;color:#667085;font-size:12px;font-weight:750}}.primary-nav-group.active{{color:#1d56c7}}</style></head>
<body><div class="workspace"><aside class="sidebar"><a class="brand" href="/admin">一键排版工具管理工作台<small>网页业务与 WPS 插件</small></a>
<nav class="primary-nav-list" aria-label="主导航">{_navigation_html(active_module, active_page)}</nav></aside>
<main class="main"><header class="topbar"><div>{kicker}<h1 id="admin-page-title">{html.escape(title)}</h1>{f'<p class="page-description">{html.escape(description)}</p>' if description else ""}</div>
<div class="top-actions">{_status_html(service_status)}<button class="button" type="button" onclick="window.location.reload()">刷新</button><a class="button" href="/">返回工具</a><form method="post" action="/admin/logout">{csrf_input}<button class="button" type="submit">退出</button></form></div></header>
{body}</main></div><script>{_DRAWER_SCRIPT}</script></body></html>"""
