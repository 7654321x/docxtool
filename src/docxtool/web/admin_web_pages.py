"""Server-rendered pages for the Web business section of the administrator workspace."""

from __future__ import annotations

import html
from collections.abc import Mapping
from urllib.parse import urlencode

from .admin_shell import (
    render_admin_shell,
    render_pagination,
    render_sort_header,
    render_status_tag,
)


_TASK_STATUSES = (
    ("", "全部状态"),
    ("queued", "排队中"),
    ("processing", "处理中"),
    ("done", "完成"),
    ("errors", "全部失败任务"),
    ("error", "任务报错"),
    ("timeout", "超时"),
    ("failed", "执行失败"),
    ("interrupted", "中断"),
    ("expired", "已过期"),
)


def _escape(value: object) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _task_status(value: object) -> tuple[str, str]:
    raw = str(value or "")
    mapping = {
        "done": ("完成", "good"),
        "queued": ("排队中", "pending"),
        "processing": ("处理中", "info"),
        "error": ("失败", "bad"),
        "timeout": ("超时", "bad"),
        "failed": ("失败", "bad"),
        "interrupted": ("中断", "bad"),
        "expired": ("已过期", "bad"),
    }
    return mapping.get(raw, (raw or "-", "info"))


def _task_filters(query: Mapping[str, object]) -> dict[str, object]:
    return {
        "q": query.get("task_q", ""),
        "status": query.get("task_status", ""),
        "format_mode": query.get("task_format_mode", ""),
        "date_range": query.get("date_range", ""),
        "start_date": query.get("start_date", ""),
        "end_date": query.get("end_date", ""),
        "page_size": query.get("recent_size", 20),
        "sort": query.get("sort", "created_at"),
        "order": query.get("order", "desc"),
    }


def _task_filter(query: Mapping[str, object]) -> str:
    current_status = str(query.get("task_status", "") or "")
    status_options = "".join(
        f'<option value="{_escape(value)}"{" selected" if value == current_status else ""}>{_escape(label)}</option>'
        for value, label in _TASK_STATUSES
    )
    current_mode = str(query.get("task_format_mode", "") or "")
    mode_options = "".join(
        f'<option value="{value}"{" selected" if value == current_mode else ""}>{label}</option>'
        for value, label in (
            ("", "全部排版类型"),
            ("official", "公文排版"),
            ("paper", "论文排版"),
            ("unrecorded", "历史未记录"),
        )
    )
    date_range = str(query.get("date_range", "") or "")
    try:
        page_size = int(query.get("recent_size", 20) or 20)
    except (TypeError, ValueError):
        page_size = 20
    return f'''<form class="filter-form" method="get" action="/admin/web/tasks">
<label>关键词<input name="q" value="{_escape(query.get('task_q', ''))}" placeholder="任务编号、文件名、IP、设备标识或归属地"></label>
<label>状态<select name="status">{status_options}</select></label>
<label>排版类型<select name="format_mode">{mode_options}</select></label>
<label>时间范围<select name="date_range"><option value=""{' selected' if not date_range else ''}>全部时间</option><option value="today"{' selected' if date_range == 'today' else ''}>今天</option><option value="7d"{' selected' if date_range == '7d' else ''}>近 7 天</option><option value="30d"{' selected' if date_range == '30d' else ''}>近 30 天</option></select></label>
<label>开始日期<input type="date" name="start_date" value="{_escape(query.get('start_date', ''))}"></label>
<label>结束日期<input type="date" name="end_date" value="{_escape(query.get('end_date', ''))}"></label>
<label>每页<select name="page_size"><option value="20"{' selected' if page_size == 20 else ''}>20</option><option value="50"{' selected' if page_size == 50 else ''}>50</option><option value="100"{' selected' if page_size == 100 else ''}>100</option></select></label>
<button class="button primary" type="submit">查询</button><a class="button" href="/admin/web/tasks">清除</a></form>'''


def _task_rows(stats: Mapping[str, object]) -> str:
    rows = []
    for row in stats.get("recent", []):
        if not isinstance(row, Mapping):
            continue
        status, tone = _task_status(row.get("status"))
        task_id = str(row.get("id") or "")
        detail_url = "/admin/web/tasks?" + urlencode({"task_id": task_id})
        drawer_url = detail_url + "&drawer=1"
        mode = str(row.get("format_mode") or "")
        mode_label = {"official": "公文排版", "paper": "论文排版"}.get(mode, "历史未记录")
        client_ip = row.get("client_ip") or row.get("ip") or "-"
        web_device_id = str(row.get("web_device_id") or "")
        device_label = web_device_id if len(web_device_id) <= 20 else f"{web_device_id[:13]}…{web_device_id[-5:]}"
        ip_location = row.get("ip_location") or "-"
        rows.append(
            f'<tr><td>{_escape(client_ip)}</td><td title="{_escape(web_device_id)}">{_escape(device_label or "-")}</td>'
            f'<td>{_escape(ip_location)}</td><td>{_escape(row.get("created_at", "-"))}</td>'
            f'<td class="cell-file">{_escape(row.get("filename", "-"))}</td>'
            f'<td>{mode_label}</td><td>{render_status_tag(status, tone)}</td>'
            f'<td>{int(row.get("duration_ms", 0) or 0) / 1000:.1f}s</td>'
            f'<td>{int(row.get("paragraphs", 0) or 0)}</td>'
            f'<td>{_escape(row.get("error_code") or "-")}</td>'
            f'<td><a class="button table-action" href="{_escape(detail_url)}" data-task-drawer-url="{_escape(drawer_url)}" data-drawer-root="#web-task-drawer-root">详情</a></td></tr>'
        )
    return "".join(rows) or '<tr><td colspan="11"><div class="empty">没有符合条件的任务</div></td></tr>'


_PIPELINE_STAGES = (
    ("IMPORT", "导入", "读取 DOCX 与物理结构"),
    ("SEGMENTATION", "分段", "建立逻辑段落边界"),
    ("RECOGNITION", "识别", "识别标题、正文与元数据"),
    ("NORMALIZATION", "规范化", "生成规范化排版结构"),
    ("ENGINE", "排版", "应用格式与渲染规则"),
    ("EXPORT", "导出", "生成最终 DOCX"),
)


def _task_pipeline_html(log_text: str) -> tuple[str, list[str]]:
    """Render only pipeline stages that can be grounded in the current task log."""
    if not log_text:
        return '<div class="empty">当前没有可用于阶段分析的日志。</div>', []
    upper_log = log_text.upper()
    observed = []
    rows = []
    for marker, label, description in _PIPELINE_STAGES:
        seen = f"[{marker}]" in upper_log
        if seen:
            observed.append(label)
        rows.append(
            f'<li class="pipeline-step{" observed" if seen else ""}"><i aria-hidden="true"></i>'
            f'<div><b>{_escape(label)}</b><span>{_escape(description)}</span></div>'
            f'<em>{"日志已观测" if seen else "当前日志未观测"}</em></li>'
        )
    if not observed:
        return (
            '<div class="empty">当前日志没有标准处理阶段标记，保留原始日志供进一步排查。</div>',
            [],
        )
    return f'<ol class="pipeline-timeline">{"".join(rows)}</ol>', observed


def _task_detail_html(
    detail: Mapping[str, object], *, log_text: str, log_state: str, drawer: bool
) -> str:
    mode = str(detail.get("format_mode") or "")
    mode_label = {"official": "公文排版", "paper": "论文排版"}.get(mode, "历史未记录")
    status, tone = _task_status(detail.get("status"))
    fields = (
        ("客户端 IP", detail.get("client_ip") or detail.get("ip") or "-"),
        ("浏览器设备标识", detail.get("web_device_id") or "-"),
        ("IP 归属地（估算）", detail.get("ip_location") or "-"),
        ("任务编号", detail.get("id") or "-"),
        ("创建时间", detail.get("created_at") or "-"),
        ("文件名", detail.get("filename") or "-"),
        ("排版类型", mode_label),
        ("文档类型", detail.get("doc_type") or "-"),
        ("模板", detail.get("preset_id") or "-"),
        ("处理模式", detail.get("processing_mode") or "-"),
        ("状态", status),
        ("耗时", f"{int(detail.get('duration_ms', 0) or 0) / 1000:.1f}s"),
        ("段落数", int(detail.get("paragraphs", 0) or 0)),
        ("错误码", detail.get("error_code") or "-"),
    )
    rendered_fields = "".join(
        f'<div><span>{_escape(label)}</span><b>{_escape(value)}</b></div>'
        for label, value in fields
    )
    log_messages = {
        "invalid_task_id": "任务编号无效，无法读取日志。",
        "not_found": "该任务没有可用的日志记录。",
        "expired": "日志文件已过期或不可用。",
    }
    rendered_log = _escape(log_text) if log_text else _escape(log_messages.get(log_state, "暂无日志内容。"))
    pipeline, observed_stages = _task_pipeline_html(log_text)
    fallback = "/admin/web/tasks?" + urlencode({"task_id": str(detail.get("id") or "")})
    diagnostic_lines = [
        f"客户端 IP：{detail.get('client_ip') or detail.get('ip') or '-'}",
        f"浏览器设备标识：{detail.get('web_device_id') or '-'}",
        f"IP 归属地（估算）：{detail.get('ip_location') or '-'}",
        f"任务：{detail.get('filename') or '-'}",
        f"任务编号：{detail.get('id') or '-'}",
        f"状态：{status}",
        f"排版类型：{mode_label}",
        f"文档类型：{detail.get('doc_type') or '-'}",
        f"模板：{detail.get('preset_id') or '-'}",
        f"处理模式：{detail.get('processing_mode') or '-'}",
        f"耗时：{int(detail.get('duration_ms', 0) or 0) / 1000:.1f}s",
        f"段落数：{int(detail.get('paragraphs', 0) or 0)}",
        f"错误码：{detail.get('error_code') or '-'}",
        f"日志已观测阶段：{' → '.join(observed_stages) if observed_stages else '无标准阶段标记'}",
    ]
    diagnostic_text = "\n".join(diagnostic_lines)
    summary = (
        '<div class="diagnostic-summary">'
        f'<div><span>状态</span>{render_status_tag(status, tone)}</div>'
        f'<div><span>总耗时</span><b>{int(detail.get("duration_ms", 0) or 0) / 1000:.2f}s</b></div>'
        f'<div><span>段落数</span><b>{int(detail.get("paragraphs", 0) or 0)}</b></div>'
        f'<div><span>错误码</span><b>{_escape(detail.get("error_code") or "-")}</b></div>'
        '</div>'
    )
    content = (
        f'<section class="panel"><div class="panel-head"><div><h2>{_escape(detail.get("filename") or "排版任务详情")}</h2>'
        '<p>保留列表上下文，在同一详情中查看诊断摘要、处理链路和脱敏日志。</p></div>'
        '<div class="top-actions"><button class="button" type="button" data-copy-target="#web-task-diagnostic-copy">复制诊断</button>'
        f'<a class="button" href="{_escape(fallback)}">打开完整详情</a></div></div>'
        f'<div class="panel-body">{summary}<div class="details-grid">{rendered_fields}</div>'
        f'<pre id="web-task-diagnostic-copy" class="diagnostic-copy-source" hidden>{_escape(diagnostic_text)}</pre></div></section>'
        '<section class="panel"><div class="panel-head"><div><h2>处理链路</h2>'
        '<p>只根据当前日志中真实出现的阶段标记展示，不推导或伪造阶段耗时。</p></div></div>'
        f'<div class="panel-body">{pipeline}</div></section>'
        '<section class="panel"><div class="panel-head"><div><h2>处理日志</h2>'
        '<p>日志按现有规则脱敏；过期或不存在时会明确显示。</p></div></div>'
        f'<pre class="log-content">{rendered_log}</pre></section>'
    )
    if not drawer:
        return content
    return (
        '<div class="admin-drawer-overlay" data-admin-drawer-overlay>'
        '<aside class="admin-detail-drawer" data-admin-drawer-panel role="dialog" aria-modal="true" '
        'aria-label="网页排版任务详情" tabindex="-1">'
        '<header class="admin-drawer-header"><h2>网页排版任务详情</h2>'
        '<a class="admin-drawer-close" href="/admin/web/tasks" data-admin-drawer-close aria-label="关闭">×</a></header>'
        f'<div class="admin-drawer-scroll">{content}</div></aside></div>'
    )


def _render_tasks(
    stats: Mapping[str, object],
    query: Mapping[str, object],
    *,
    task_detail: Mapping[str, object] | None,
    task_log: str,
    task_log_state: str,
    drawer: bool,
) -> str:
    if task_detail:
        return _task_detail_html(
            task_detail, log_text=task_log, log_state=task_log_state, drawer=drawer
        )
    filters = _task_filters(query)
    sort = str(filters["sort"] or "created_at")
    order = str(filters["order"] or "desc")
    sortable = {
        "created_at": "created_at",
        "filename": "filename",
        "format_mode": "format_mode",
        "status": "status",
        "duration_ms": "duration_ms",
        "paragraphs": "paragraphs",
    }
    headers = "".join(
        render_sort_header(
            label,
            key,
            path="/admin/web/tasks",
            filters=filters,
            sort=sort,
            order=order,
            sortable_fields=sortable,
        )
        for label, key in (
            ("IP 地址", ""),
            ("浏览器设备标识", ""),
            ("IP 归属地", ""),
            ("创建时间", "created_at"),
            ("文件名", "filename"),
            ("排版类型", "format_mode"),
            ("状态", "status"),
            ("耗时", "duration_ms"),
            ("段落数", "paragraphs"),
            ("错误码", ""),
            ("详情", ""),
        )
    )
    page = int(stats.get("recent_page", 1) or 1)
    page_size = int(stats.get("recent_size", 20) or 20)
    total = int(stats.get("recent_total", 0) or 0)
    return (
        '<section class="panel"><div class="panel-head"><div><h2>Web 排版任务</h2>'
        '<p>任务编号、文档类型、模板和日志收纳在详情中。</p></div></div>'
        f'{_task_filter(query)}<div class="table-wrap"><table><thead><tr>{headers}</tr></thead>'
        f'<tbody>{_task_rows(stats)}</tbody></table></div>'
        f'{render_pagination("/admin/web/tasks", filters, page=page, page_size=page_size, total=total)}'
        '</section><div id="web-task-drawer-root" hidden></div>'
    )


def _render_security(
    stats: Mapping[str, object], query: Mapping[str, object], csrf_input: str
) -> str:
    filters = {
        "q": query.get("ip_q", ""),
        "status": query.get("ip_status", ""),
        "page_size": stats.get("ip_size", 20),
        "sort": query.get("ip_sort", "last"),
        "order": query.get("order", "desc"),
        "date_range": query.get("date_range", ""),
        "start_date": query.get("start_date", ""),
        "end_date": query.get("end_date", ""),
    }
    sort = str(filters["sort"] or "last")
    order = str(filters["order"] or "desc")
    sortable = {"tasks": "c", "failed": "error", "last": "last", "status": "banned"}
    headers = "".join(
        render_sort_header(
            label,
            key,
            path="/admin/web/security",
            filters=filters,
            sort=sort,
            order=order,
            sortable_fields=sortable,
        )
        for label, key in (
            ("IP", ""),
            ("任务数", "tasks"),
            ("失败数", "failed"),
            ("最近活动", "last"),
            ("状态", "status"),
            ("操作", ""),
        )
    )
    rows = []
    for item in stats.get("top_ips", []):
        if not isinstance(item, Mapping):
            continue
        raw_ip = str(item.get("ip", "") or "")
        ip = _escape(raw_ip)
        detail_url = "/admin/web/security?" + urlencode({"ip": raw_ip})
        banned = bool(item.get("banned"))
        state = render_status_tag("已封禁" if banned else "正常", "bad" if banned else "good")
        if banned:
            operation = '<a class="button" href="#blocked-ips">查看封禁记录</a>'
        else:
            operation = (
                f'<form method="post" action="/ban">{csrf_input}'
                f'<input type="hidden" name="ip" value="{ip}"><input type="hidden" name="reason" value="admin_workspace">'
                '<button class="button" type="submit">封禁</button></form>'
            )
        rows.append(
            f'<tr><td><a href="{_escape(detail_url)}">{ip}</a></td>'
            f'<td>{int(item.get("c", 0) or 0)}</td><td>{int(item.get("error", 0) or 0)}</td>'
            f'<td>{_escape(item.get("last", "-"))}</td><td>{state}</td><td>{operation}</td></tr>'
        )
    banned_rows = []
    for item in stats.get("banned_ips", []):
        if not isinstance(item, Mapping):
            continue
        ip = _escape(item.get("ip", ""))
        banned_rows.append(
            f'<tr><td>{ip}</td><td>{_escape(item.get("reason", ""))}</td>'
            f'<td>{_escape(item.get("created_at", "-"))}</td>'
            f'<td><form method="post" action="/unban">{csrf_input}'
            f'<input type="hidden" name="ip" value="{ip}"><button class="button" type="submit">解封</button></form></td></tr>'
        )
    date_range = str(query.get("date_range", "") or "")
    try:
        page_size = int(stats.get("ip_size", 20) or 20)
    except (TypeError, ValueError):
        page_size = 20
    filter_form = f'''<form class="filter-form" method="get" action="/admin/web/security">
<label>IP<input name="q" value="{_escape(query.get('ip_q', ''))}" placeholder="搜索 IP"></label>
<label>状态<select name="status"><option value=""{' selected' if not query.get('ip_status') else ''}>全部状态</option><option value="normal"{' selected' if query.get('ip_status') == 'normal' else ''}>正常</option><option value="banned"{' selected' if query.get('ip_status') == 'banned' else ''}>已封禁</option></select></label>
<label>时间范围<select name="date_range"><option value=""{' selected' if not date_range else ''}>全部时间</option><option value="today"{' selected' if date_range == 'today' else ''}>今天</option><option value="7d"{' selected' if date_range == '7d' else ''}>近 7 天</option><option value="30d"{' selected' if date_range == '30d' else ''}>近 30 天</option></select></label>
<label>开始日期<input type="date" name="start_date" value="{_escape(query.get('start_date', ''))}"></label><label>结束日期<input type="date" name="end_date" value="{_escape(query.get('end_date', ''))}"></label>
<label>每页<select name="page_size"><option value="20"{' selected' if page_size == 20 else ''}>20</option><option value="50"{' selected' if page_size == 50 else ''}>50</option><option value="100"{' selected' if page_size == 100 else ''}>100</option></select></label>
<button class="button primary" type="submit">查询</button><a class="button" href="/admin/web/security">清除</a></form>'''
    pager_filters = {**filters, "page": stats.get("ip_page", 1), "page_size": page_size}
    pager = render_pagination(
        "/admin/web/security",
        pager_filters,
        page=int(stats.get("ip_page", 1) or 1),
        page_size=page_size,
        total=int(stats.get("ip_total", 0) or 0),
    )
    rendered_rows = "".join(rows) or '<tr><td colspan="6"><div class="empty">暂无 IP 活动</div></td></tr>'
    rendered_banned_rows = "".join(banned_rows) or '<tr><td colspan="4"><div class="empty">当前没有封禁记录</div></td></tr>'
    return (
        '<section class="panel"><div class="panel-head"><div><h2>安全与访问</h2>'
        '<p>按 IP 汇总任务与失败情况；封禁操作沿用现有管理员 CSRF 边界。</p></div></div>'
        f'{filter_form}<div class="table-wrap"><table><thead><tr>{headers}</tr></thead>'
        f'<tbody>{rendered_rows}</tbody></table></div>{pager}</section>'
        '<section class="panel" id="blocked-ips"><div class="panel-head"><div><h2>封禁管理</h2>'
        '<p>解封操作统一在这里执行，包含没有近期任务活动的封禁 IP。</p></div></div>'
        '<div class="table-wrap"><table><thead><tr><th>IP</th><th>原因</th><th>创建时间</th><th>操作</th></tr></thead>'
        f'<tbody>{rendered_banned_rows}</tbody></table></div></section>'
    )


def _render_runtime(
    readiness: Mapping[str, object],
    runtime: Mapping[str, object],
    limit: Mapping[str, object],
    csrf_input: str,
) -> str:
    checks = readiness.get("checks", {}) if isinstance(readiness.get("checks"), Mapping) else {}
    check_rows = "".join(
        f'<tr><td>{_escape(name)}</td><td class="{"ok" if value else "bad"}>{"正常" if value else "异常"}</td></tr>'
        for name, value in checks.items()
    ) or '<tr><td colspan="2"><div class="empty">没有可用的健康检查数据</div></td></tr>'
    enabled = " checked" if bool(limit.get("enabled")) else ""
    return f'''<div class="metric-grid"><div class="metric"><b>{int(runtime.get('queued', 0) or 0)}</b><span>排队任务</span></div><div class="metric"><b>{int(runtime.get('processing', 0) or 0)}</b><span>处理中</span></div><div class="metric"><b>{int(runtime.get('max_workers', 0) or 0)}</b><span>并发上限</span></div><div class="metric"><b>{_escape(runtime.get('version', '-'))}</b><span>服务版本</span></div></div>
<section class="panel"><div class="panel-head"><div><h2>上传限额</h2><p>沿用现有访问频率限制配置</p></div></div><div class="panel-body"><form class="filter-form" method="post" action="/limit">{csrf_input}<label class="filter-checkbox">状态<span><input type="checkbox" name="enabled" value="1"{enabled}> 启用</span></label><label>时间窗口（秒）<input type="number" min="1" name="window_seconds" value="{int(limit.get('window_seconds', 0) or 0)}"></label><label>允许次数<input type="number" min="1" name="count" value="{int(limit.get('count', 0) or 0)}"></label><button class="button primary" type="submit">保存设置</button></form></div></section>
<section class="panel"><div class="panel-head"><div><h2>就绪检查</h2><p>只展示当前服务实际提供的健康结果</p></div></div><div class="table-wrap"><table><thead><tr><th>检查项</th><th>结果</th></tr></thead><tbody>{check_rows}</tbody></table></div></section>'''


def _row_value(row: object, key: str, default: object = "") -> object:
    """Read a field from either a mapping or a SQLite row without inventing a value."""
    if isinstance(row, Mapping):
        return row.get(key, default)
    try:
        return row[key]  # type: ignore[index]
    except (KeyError, IndexError, TypeError):
        return default


def render_admin_web_ip_detail_page(
    *,
    ip: str,
    activity: list[Mapping[str, object]],
    total: int,
    last_hour: int,
    banned: bool,
    csrf_input: str,
    readiness: Mapping[str, object],
) -> str:
    """Render one validated IP detail inside the canonical Web security page shell."""
    rows = []
    for item in activity:
        label, tone = _task_status(item.get("status"))
        task_url = "/admin/web/tasks?" + urlencode({"task_id": str(item.get("id") or "")})
        rows.append(
            f'<tr><td>{_escape(item.get("created_at", "-"))}</td><td>{_escape(item.get("filename", "-"))}</td>'
            f'<td>{int(item.get("file_size", 0) or 0) // 1024} KB</td><td>{int(item.get("paragraphs", 0) or 0)}</td>'
            f'<td>{int(item.get("duration_ms", 0) or 0) / 1000:.1f}s</td>'
            f'<td>{render_status_tag(label, tone)}</td><td><a class="button table-action" href="{_escape(task_url)}">任务详情与日志</a></td></tr>'
        )
    action = (
        f'<form method="post" action="/unban">{csrf_input}<input type="hidden" name="ip" value="{_escape(ip)}">'
        '<button class="button" type="submit">解封 IP</button></form>'
        if banned
        else f'<form method="post" action="/ban">{csrf_input}<input type="hidden" name="ip" value="{_escape(ip)}">'
        '<input type="hidden" name="reason" value="admin_workspace"><button class="button primary" type="submit">封禁 IP</button></form>'
    )
    body = f'''<div class="metric-grid"><div class="metric"><b>{int(total)}</b><span>总任务数</span></div><div class="metric"><b>{int(last_hour)}</b><span>最近 1 小时</span></div><div class="metric {'bad' if banned else 'good'}"><b>{'已封禁' if banned else '正常'}</b><span>当前状态</span></div></div>
<section class="panel"><div class="panel-head"><div><h2>IP 详情：{_escape(ip)}</h2><p>该 IP 关联的最近网页排版任务和安全状态。</p></div><div class="top-actions"><a class="button" href="/admin/web/security">返回安全与访问</a>{action}</div></div><div class="table-wrap"><table><thead><tr><th>时间</th><th>文件名</th><th>大小</th><th>段落</th><th>耗时</th><th>状态</th><th>任务详情</th></tr></thead><tbody>{''.join(rows) or '<tr><td colspan="7"><div class="empty">暂无该 IP 的任务记录</div></td></tr>'}</tbody></table></div></section>'''
    return render_admin_shell(
        title="安全与访问 · IP 详情",
        active_module="web",
        active_page="security",
        body=body,
        csrf_input=csrf_input,
        service_status={"web": bool(readiness.get("ok"))},
    )


def render_admin_web_task_log_page(
    *, task_id: str, row: object, log_text: str, readiness: Mapping[str, object]
) -> str:
    """Keep the legacy log route while making task details the canonical entry."""
    body = f'''<section class="panel"><div class="panel-head"><div><h2>处理日志：{_escape(task_id)}</h2><p>日志内容已脱敏；不显示本机绝对路径或认证凭据。</p></div><a class="button" href="/admin/web/tasks?{urlencode({'task_id': task_id})}">返回任务详情</a></div><div class="panel-body"><div class="details-grid"><div><span>文件</span><b>{_escape(_row_value(row, 'filename', '-'))}</b></div><div><span>状态</span><b>{_escape(_row_value(row, 'status', '-'))}</b></div><div><span>创建时间</span><b>{_escape(_row_value(row, 'created_at', '-'))}</b></div><div><span>处理耗时</span><b>{int(_row_value(row, 'duration_ms', 0) or 0) / 1000:.1f}s</b></div><div><span>错误码</span><b>{_escape(_row_value(row, 'error_code', '-') or '-')}</b></div></div></div><pre class="log-content">{_escape(log_text)}</pre></section>'''
    return render_admin_shell(
        title="处理日志",
        active_module="web",
        active_page="tasks",
        body=body,
        csrf_input="",
        service_status={"web": bool(readiness.get("ok"))},
    )


def render_admin_web_page(
    *,
    section: str,
    stats: Mapping[str, object],
    query: Mapping[str, object],
    readiness: Mapping[str, object],
    runtime: Mapping[str, object],
    limit: Mapping[str, object],
    csrf_input: str,
    task_detail: Mapping[str, object] | None = None,
    task_log: str = "",
    task_log_state: str = "",
    drawer: bool = False,
) -> str:
    """Render one Web business page inside the shared administrator shell."""
    if section == "tasks" and task_detail:
        detail_html = _render_tasks(
            stats,
            query,
            task_detail=task_detail,
            task_log=task_log,
            task_log_state=task_log_state,
            drawer=drawer,
        )
        if drawer:
            return detail_html
        body = '<p><a class="button" href="/admin/web/tasks">返回排版任务</a></p>' + detail_html
        title = "Web 排版任务详情"
    elif section == "security":
        body = _render_security(stats, query, csrf_input)
        title = "安全与访问"
    elif section == "runtime":
        body = _render_runtime(readiness, runtime, limit, csrf_input)
        title = "运行设置"
    else:
        body = _render_tasks(
            stats,
            query,
            task_detail=None,
            task_log="",
            task_log_state="",
            drawer=False,
        )
        title = "排版任务"
        section = "tasks"
    return render_admin_shell(
        title=title,
        active_module="system" if section == "runtime" else "web",
        active_page=section,
        body=body,
        csrf_input=csrf_input,
        service_status={"web": bool(readiness.get("ok"))},
    )
