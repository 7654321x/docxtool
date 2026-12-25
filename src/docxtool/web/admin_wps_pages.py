"""Server-rendered WPS administration pages with gate-controlled Phase B actions."""

from __future__ import annotations

import html
from collections.abc import Mapping
from datetime import datetime
from urllib.parse import quote, urlencode

from docxtool.wps_server.diagnostic_contract import PHASES
from docxtool.wps_server.ip_location import ip_location_label

from .admin_shell import (
    render_admin_shell,
    render_pagination,
    render_sort_header,
    render_status_tag,
    render_trend_chart,
)


_IDENTITY_STATUS_OPTIONS = (("", "全部状态"), ("online", "在线"), ("offline", "离线"), ("disabled", "停用"))
_REQUEST_STATUS_OPTIONS = (("", "全部"), ("authorized", "待回报"), ("success", "成功"), ("failed", "失败"))
_COMMAND_LABELS = {
    "preview": "公文预览",
    "apply": "公文排版",
    "paper_preview": "论文预览",
    "paper_apply": "论文排版",
}


def _escape(value: object) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _time(value: object) -> str:
    if not value:
        return "-"
    try:
        return datetime.fromtimestamp(int(value)).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, OverflowError, OSError):
        return "-"


def _status(value: object) -> tuple[str, str]:
    raw = str(value or "")
    mapping = {
        "online": ("在线", "good"),
        "offline": ("离线", "info"),
        "active": ("正常", "good"),
        "disabled": ("停用", "bad"),
        "authorized": ("待回报", "pending"),
        "success": ("成功", "good"),
        "failed": ("失败", "bad"),
        "denied": ("已拒绝", "bad"),
    }
    return mapping.get(raw, (raw or "-", "info"))


def _command_label(value: object) -> str:
    return _COMMAND_LABELS.get(str(value or ""), str(value or "-"))


def _source_label(value: object) -> str:
    return {
        "current": "现行机器码",
        "legacy": "历史账号",
    }.get(str(value or ""), "-")


def _wps_task_url(
    filters: Mapping[str, object], *, request_id: str = "", drawer: bool = False
) -> str:
    """Keep the current WPS task-list state when opening or closing a detail drawer."""
    params = {}
    for key in (
        "q", "status", "version", "command", "source", "user_id", "device_id",
        "date_range", "start_date", "end_date", "sort", "order", "page", "page_size",
    ):
        value = filters.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if not text or (key == "page" and text == "1") or (key == "page_size" and text == "20"):
            continue
        params[key] = text
    if request_id:
        params["request_id"] = request_id
    if drawer:
        params["drawer"] = "1"
    query = urlencode(params)
    return "/admin/wps/tasks" + (f"?{query}" if query else "")


def _identity_status(row: Mapping[str, object]) -> object:
    """Return the server-derived combined online/disabled identity state."""
    return row.get("identity_status") or row.get("device_status") or row.get("status")


def _machine_code(row: Mapping[str, object]) -> str:
    """Return the public machine identity without exposing the hidden username."""
    return str(row.get("machine_code") or "-")


def _ip_location(row: Mapping[str, object]) -> str:
    """Display geolocation in Chinese; live IP data is an estimate, not GPS."""
    return ip_location_label(
        row.get("last_ip"), row.get("last_ip_country"),
        row.get("last_ip_region"), row.get("last_ip_city"),
    )[0]


def _ip_location_source(row: Mapping[str, object]) -> str:
    return ip_location_label(
        row.get("last_ip"), row.get("last_ip_country"),
        row.get("last_ip_region"), row.get("last_ip_city"),
    )[1]


def _pager(path: str, result: Mapping[str, object], filters: Mapping[str, object]) -> str:
    return render_pagination(
        path,
        filters,
        page=int(result.get("page", 1) or 1),
        page_size=int(result.get("page_size", 20) or 20),
        total=int(result.get("total", 0) or 0),
    )


def _filters(
    path: str,
    filters: Mapping[str, object],
    *,
    online: bool = False,
    version: bool = False,
    placeholder: str = "账号、设备或请求编号",
    request_status: bool = False,
    source: bool = False,
    region: bool = False,
    command: bool = False,
    dates: bool = False,
) -> str:
    current_status = str(filters.get("status", "") or "")
    status_options = _REQUEST_STATUS_OPTIONS if request_status else _IDENTITY_STATUS_OPTIONS
    status_field = "".join(
        f'<option value="{value}"{" selected" if value == current_status else ""}>{label}</option>'
        for value, label in status_options
    )
    source_field = ""
    if source:
        current_source = str(filters.get("source", "") or "")
        source_options = (("", "全部记录"), ("current", "现行机器码任务"), ("legacy", "历史账号档案"))
        source_field = '<label>来源<select name="source">' + "".join(
            f'<option value="{value}"{" selected" if value == current_source else ""}>{label}</option>'
            for value, label in source_options
        ) + "</select></label>"
    version_field = ""
    if version:
        version_field = f'<label>版本<input name="version" value="{_escape(filters.get("version", ""))}" placeholder="插件版本"></label>'
    region_field = f'<label>IP 归属地<input name="region" value="{_escape(filters.get("region", ""))}" placeholder="地区或城市"></label>' if region else ""
    command_field = ""
    if command:
        current_command = str(filters.get("command", "") or "")
        command_options = "".join(
            f'<option value="{key}"{" selected" if key == current_command else ""}>{label}</option>'
            for key, label in _COMMAND_LABELS.items()
        )
        command_field = f'<label>排版类型<select name="command"><option value="">全部</option>{command_options}</select></label>'
    date_fields = ""
    if dates:
        date_range = str(filters.get("date_range", "") or "")
        date_fields = (
            f'<label>范围<select name="date_range"><option value="">全部时间</option>'
            f'<option value="today"{" selected" if date_range == "today" else ""}>今天</option>'
            f'<option value="7d"{" selected" if date_range == "7d" else ""}>近 7 天</option>'
            f'<option value="30d"{" selected" if date_range == "30d" else ""}>近 30 天</option></select></label>'
            f'<label>开始日期<input type="date" name="start_date" value="{_escape(filters.get("start_date", ""))}"></label>'
            f'<label>结束日期<input type="date" name="end_date" value="{_escape(filters.get("end_date", ""))}"></label>'
        )
    try:
        page_size = int(filters.get("page_size", 20) or 20)
    except (TypeError, ValueError):
        page_size = 20
    scoped_fields = ""
    if path == "/admin/wps/tasks":
        scoped_fields = "".join(
            f'<input type="hidden" name="{key}" value="{_escape(filters.get(key, ""))}">'
            for key in ("user_id", "device_id") if filters.get(key)
        )
    return f"""<form class="filter-form" method="get" action="{_escape(path)}">{scoped_fields}<label>关键词<input name="q" value="{_escape(filters.get('q', ''))}" placeholder="{_escape(placeholder)}"></label><label>状态<select name="status">{status_field}</select></label>{source_field}{region_field}{version_field}{command_field}{date_fields}<label>每页<select name="page_size"><option value="20"{' selected' if page_size == 20 else ''}>20</option><option value="50"{' selected' if page_size == 50 else ''}>50</option><option value="100"{' selected' if page_size == 100 else ''}>100</option></select></label><button class="button primary" type="submit">查询</button><a class="button" href="{_escape(path)}">清除</a></form>"""


def _user_url(user_id: object, *, tab: str = "", drawer: bool = False, device_id: object = "") -> str:
    """Build one safe canonical user-detail URL for full-page and drawer navigation."""
    path = f"/admin/wps/users/{quote(str(user_id or ''), safe='')}"
    values: dict[str, str] = {}
    if drawer:
        values["drawer"] = "1"
    if tab and tab != "overview":
        values["tab"] = tab
    if device_id:
        values["device_id"] = str(device_id)
    return path + (f"?{urlencode(values)}" if values else "")


def _user_tabs(user_id: object, tab: str, *, drawer: bool, device_id: object = "") -> str:
    """Render the same tab model for a full user page and the progressive drawer."""
    tabs = (
        ("overview", "身份概览"),
        ("devices", "设备与状态"),
        ("manage", "账号与通知"),
    )
    links = []
    for key, label in tabs:
        href = _user_url(user_id, tab=key, device_id=device_id)
        drawer_url = _user_url(user_id, tab=key, drawer=True, device_id=device_id)
        drawer_attribute = f' data-user-drawer-url="{_escape(drawer_url)}"' if drawer else ""
        root_attribute = ' data-drawer-root="#wps-user-drawer-root"' if drawer else ""
        links.append(
            f'<a class="tab{" active" if key == tab else ""}" href="{_escape(href)}"{drawer_attribute}'
            f'{root_attribute}>{label}</a>'
        )
    return "".join(links)


def _paragraph_count(value: object) -> str:
    """Render unknown historical counts as unavailable, not zero."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return "—"
    return str(value)


def _duration(value: object) -> str:
    """Present a real persisted duration without inventing a value for missing data."""
    try:
        milliseconds = max(0, int(value))
    except (TypeError, ValueError):
        return "-"
    if not milliseconds:
        return "-"
    seconds = f"{milliseconds / 1000:.2f}".rstrip("0").rstrip(".")
    return f"{seconds} 秒"


_USER_DETAIL_STYLE = """
<style>
body.user-drawer-open{overflow:hidden}.user-detail-link{color:var(--blue);font-weight:650}.user-detail-link:hover{color:#dbeafe;text-decoration:underline}
.user-drawer-overlay{position:fixed;inset:0;z-index:20;display:flex;justify-content:flex-end;background:rgba(1,8,18,.48)}.user-detail-drawer{width:min(46vw,860px);min-width:560px;height:100dvh;display:flex;flex-direction:column;overflow:hidden;border-left:1px solid var(--line);background:#09172a;box-shadow:-22px 0 52px rgba(0,0,0,.35);outline:0}.user-drawer-header{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:17px 18px;border-bottom:1px solid var(--line);background:linear-gradient(180deg,rgba(18,35,59,.94),rgba(9,23,42,.94))}.user-drawer-header h2{margin:0;font-size:17px}.user-drawer-close{display:grid;place-items:center;width:30px;height:30px;border:1px solid var(--line);border-radius:7px;background:rgba(255,255,255,.03);color:#c8d6e9;font-size:20px;line-height:1}.user-drawer-close:hover{border-color:rgba(246,200,95,.42);color:#ffe7a4}.user-drawer-scroll{overflow:auto;padding:14px 16px 24px}.user-summary{padding:15px;border:1px solid var(--line);border-radius:10px;background:linear-gradient(145deg,rgba(18,35,59,.9),rgba(10,24,42,.9))}.user-summary-top{display:flex;align-items:flex-start;justify-content:space-between;gap:14px}.user-identity{display:flex;align-items:center;gap:11px;min-width:0}.user-avatar{display:grid;flex:0 0 auto;place-items:center;width:37px;height:37px;border-radius:50%;background:linear-gradient(135deg,#355273,#182a45);color:#eff6ff;font-weight:800}.user-identity h3{margin:0;font-size:16px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.user-identity .status-tag{margin-top:5px}.user-summary-meta{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:7px 14px;margin:13px 0 0}.user-summary-meta div{min-width:0;color:var(--muted);font-size:10px}.user-summary-meta b{display:block;margin-top:3px;color:#c8d6e9;font-size:11px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.user-summary-actions{display:flex;justify-content:flex-end;gap:6px;flex-wrap:wrap;margin-top:13px}.drawer-action{display:inline-flex;align-items:center;justify-content:center;min-height:30px;padding:0 9px;border:1px solid var(--line);border-radius:6px;background:rgba(255,255,255,.03);color:#c8d6e9;font-size:11px}.drawer-action:hover{border-color:rgba(246,200,95,.42);color:#ffe7a4}.drawer-action.danger{border-color:rgba(251,113,133,.35);color:#fecdd3}.drawer-tabs{display:flex;gap:3px;overflow:auto;margin:14px -16px 0;padding:0 16px;border-bottom:1px solid var(--line)}.drawer-tabs .tab{flex:0 0 auto;border-radius:7px 7px 0 0}.drawer-content{padding-top:14px}.detail-overview-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}.detail-card{min-width:0;padding:13px;border:1px solid rgba(160,181,215,.14);border-radius:9px;background:rgba(255,255,255,.025)}.detail-card h3{margin:0 0 12px;font-size:13px}.detail-card strong{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:15px}.detail-card .hint{margin-top:3px}.detail-facts{display:grid;gap:8px;margin:12px 0 0}.detail-facts div{display:flex;align-items:baseline;justify-content:space-between;gap:8px;color:var(--muted);font-size:11px}.detail-facts b{min-width:0;color:#c8d6e9;font-size:11px;font-weight:600;text-align:right;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.detail-facts .ok{color:var(--green)}.detail-facts .bad{color:#ff9cab}.usage-section{margin-top:12px;padding:13px;border:1px solid rgba(160,181,215,.14);border-radius:9px;background:rgba(255,255,255,.02)}.usage-section h3{margin:0 0 11px;font-size:13px}.usage-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}.usage-metric{min-width:0;padding:10px;border-radius:7px;background:rgba(18,35,59,.8)}.usage-metric b{display:block;font-size:19px}.usage-metric span{display:block;margin-top:4px;color:var(--muted);font-size:10px}.usage-metric.good b{color:var(--green)}.usage-metric.bad b{color:#ff9cab}.drawer-empty{padding:24px 14px;color:var(--muted);font-size:12px;text-align:center}
@media(max-width:780px){.user-detail-drawer{width:100%;min-width:0}.user-drawer-scroll{padding:12px}.drawer-tabs{margin-left:-12px;margin-right:-12px;padding-left:12px;padding-right:12px}.detail-overview-grid{grid-template-columns:1fr}.usage-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.user-summary-top{display:block}.user-summary-actions{justify-content:flex-start}.user-summary-meta{grid-template-columns:1fr 1fr}}
</style>
"""


_USER_DRAWER_SCRIPT = """
<script>
(function(){
  var root=document.getElementById('wps-user-drawer-root');
  if(!root||root.dataset.bound==='true'){return;}
  root.dataset.bound='true';
  var lastTrigger=null;
  function closeDrawer(){root.hidden=true;root.innerHTML='';document.body.classList.remove('user-drawer-open');if(lastTrigger){lastTrigger.focus();}lastTrigger=null;}
  function focusDrawer(){var drawer=root.querySelector('[data-user-detail-drawer]');if(drawer){drawer.focus();}}
  async function openDrawer(trigger,url){lastTrigger=trigger;root.hidden=false;document.body.classList.add('user-drawer-open');root.innerHTML='<div class="user-drawer-overlay" data-user-drawer-overlay><aside class="user-detail-drawer" role="dialog" aria-modal="true" aria-label="WPS 用户详情" tabindex="-1"><header class="user-drawer-header"><h2>正在加载用户详情</h2><a class="user-drawer-close" href="/admin/wps/users" data-user-drawer-close aria-label="关闭用户详情">×</a></header></aside></div>';focusDrawer();try{var response=await window.fetch(url,{credentials:'same-origin',headers:{Accept:'text/html'}});if(response.redirected){window.location.assign(response.url);return;}if(!response.ok){throw new Error('DETAIL_LOAD_FAILED');}root.innerHTML=await response.text();focusDrawer();}catch(error){root.innerHTML='<div class="user-drawer-overlay" data-user-drawer-overlay><aside class="user-detail-drawer" role="dialog" aria-modal="true" aria-label="用户详情加载失败" tabindex="-1"><header class="user-drawer-header"><h2>用户详情</h2><a class="user-drawer-close" href="/admin/wps/users" data-user-drawer-close aria-label="关闭用户详情">×</a></header><p class="drawer-empty">用户详情加载失败，请刷新后重试。</p></aside></div>';focusDrawer();}}
  document.addEventListener('click',function(event){var node=event.target;if(!node||!node.closest){return;}if(node.closest('[data-user-drawer-close]')){event.preventDefault();closeDrawer();return;}var overlay=node.closest('[data-user-drawer-overlay]');if(overlay&&node===overlay){closeDrawer();return;}var link=node.closest('[data-user-drawer-url]');if(!link){return;}var url=link.getAttribute('data-user-drawer-url');if(!url){return;}event.preventDefault();openDrawer(link,url);});
  document.addEventListener('keydown',function(event){if(root.hidden){return;}if(event.key==='Escape'){event.preventDefault();closeDrawer();return;}if(event.key!=='Tab'){return;}var drawer=root.querySelector('[data-user-detail-drawer],.user-detail-drawer');if(!drawer){return;}var focusable=drawer.querySelectorAll('a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])');if(!focusable.length){event.preventDefault();drawer.focus();return;}var first=focusable[0];var last=focusable[focusable.length-1];if(event.shiftKey&&document.activeElement===first){event.preventDefault();last.focus();}else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus();}});
  document.addEventListener('submit',function(event){var form=event.target;if(!form||!form.matches||!form.matches('form[data-confirm]')){return;}if(!window.confirm(form.dataset.confirm||'确认执行此操作？')){event.preventDefault();}});
}());
</script>
"""


def _service_status() -> dict[str, bool]:
    """The page reached this point only after the WPS database query succeeded."""
    return {"wps_data": True}


def _status_form(
    *,
    resource: str,
    resource_id: object,
    current_status: object,
    csrf_input: str,
) -> str:
    """Render a small POST-only toggle using the server-owned mutation endpoint."""
    target = "disabled" if str(current_status) == "active" else "active"
    label = "停用" if target == "disabled" else "恢复"
    subject = "账号" if resource == "users" else "设备"
    confirmation = (
        f"确认停用该{subject}并撤销其当前公网会话？"
        if target == "disabled"
        else f"确认恢复该{subject}？"
    )
    return (
        f'<form class="inline-form" method="post" action="/admin/wps/{resource}/{_escape(resource_id)}/status" data-confirm="{confirmation}">'
        f'{csrf_input}<input type="hidden" name="status" value="{target}">'
        f'<button class="button{" danger" if target == "disabled" else ""}" type="submit">{label}</button></form>'
    )


def _audit_event_label(value: object) -> str:
    """Present persisted audit event names without hiding the stable event identity."""
    labels = {
        "wps.admin.user.status.updated": "账号状态已更新",
        "wps.admin.device.status.updated": "设备状态已更新",
        "wps.admin.user.password_reset": "密码已重置",
        "wps.admin.notification.sent": "通知已发送",
        "wps.admin.user.deleted": "账号已彻底删除",
        "wps.admin.user.delete.denied": "账号删除被拒绝",
    }
    raw = str(value or "")
    return labels.get(raw, raw or "-")


def render_wps_overview_page(
    *,
    summary: Mapping[str, object],
    trend: list[Mapping[str, object]],
    recent: list[Mapping[str, object]] | None = None,
    csrf_input: str,
) -> str:
    """Render the WPS operation overview using only queried WPS database data."""
    today_success = int(summary.get("today_success", summary.get("success", 0)) or 0)
    today_failed = int(summary.get("today_failed", summary.get("failed", 0)) or 0)
    today_completed = today_success + today_failed
    success_rate = "-" if not today_completed else f"{today_success / today_completed * 100:.1f}%"
    historical_pending = int(summary.get("historical_pending", 0) or 0)
    failed = int(summary.get("today_failed", summary.get("failed", 0)) or 0)
    operation_links = (
        '<div class="action-strip">'
        f'<a href="/admin/wps/machines"><b>设备身份管理</b><span>查看机器码登记和客户端版本</span></a>'
        f'<a href="/admin/wps/tasks?source=legacy&amp;status=authorized"><b>历史未终结请求 · {historical_pending}</b><span>只读历史账号档案，不参与当前运营统计</span></a>'
        f'<a href="/admin/wps/tasks?status=failed&amp;date_range=today"><b>今日失败 · {failed}</b><span>查看排版失败记录</span></a>'
        '</div>'
    )
    body = f"""<div class="metric-grid"><div class="metric"><b>{int(summary.get('users', 0) or 0)}</b><span>设备身份</span></div><div class="metric"><b>{int(summary.get('online_devices', 0) or 0)}</b><span>最近登记机器（非在线状态）</span></div><div class="metric"><b>{int(summary.get('today_requests', summary.get('requests', 0)) or 0)}</b><span>今日排版记录</span></div><div class="metric"><b>{success_rate}</b><span>今日排版成功率</span></div></div>
<section class="panel"><div class="panel-head"><div><h2>现行机器码任务趋势</h2><p>仅统计机器码模式已上报的任务；历史账号记录在任务页单独筛选。</p></div></div>{render_trend_chart(trend, (("total", "WPS 排版", "#19a974"),), aria_label="WPS 近七天现行机器码排版趋势")}</section><section class="panel"><div class="panel-head"><div><h2>运行事项</h2><p>快捷入口不重复放置任务列表或设备操作。</p></div></div>{operation_links}</section>"""
    return render_admin_shell(title="WPS 运行总览", active_module="wps", active_page="overview", body=body, csrf_input=csrf_input, service_status=_service_status())


def render_wps_users_page(
    *,
    result: Mapping[str, object],
    filters: Mapping[str, object],
    csrf_input: str,
    mutations_enabled: bool = False,
) -> str:
    """Render the paged WPS user list with a progressive user-detail drawer."""
    rows = []
    for row in result.get("rows", []):
        label, class_name = _status(_identity_status(row))
        detail_url = _user_url(row.get("id"), device_id=row.get("device_id"))
        drawer_url = _user_url(row.get("id"), drawer=True, device_id=row.get("device_id"))
        rows.append(
            f'<tr><td>{_escape(_machine_code(row))}</td><td title="{_escape(_ip_location_source(row))}">{_escape(_ip_location(row))}</td><td>{render_status_tag(label, class_name)}</td><td>{_time(row.get("last_seen_at"))}</td><td>{int(row.get("format_total", 0) or 0)}</td><td>{_escape(row.get("app_version", "-") or "-")}</td><td><a class="user-detail-link" href="{_escape(detail_url)}" data-user-drawer-url="{_escape(drawer_url)}" data-drawer-root="#wps-user-drawer-root">详情</a></td></tr>'
        )
    filters = {**filters, "sort": str(filters.get("sort") or "last_seen_at"), "order": str(filters.get("order") or "desc")}
    sortable = {"last_seen_at": "d.last_seen_at", "format_total": "format_total", "app_version": "d.app_version", "status": "identity_status"}
    headers = "".join((
        render_sort_header("机器码", "", path="/admin/wps/users", filters=filters, sort=filters["sort"], order=filters["order"], sortable_fields=sortable),
        render_sort_header("IP 归属地（估算）", "", path="/admin/wps/users", filters=filters, sort=filters["sort"], order=filters["order"], sortable_fields=sortable),
        render_sort_header("状态", "status", path="/admin/wps/users", filters=filters, sort=filters["sort"], order=filters["order"], sortable_fields=sortable),
        render_sort_header("最后在线", "last_seen_at", path="/admin/wps/users", filters=filters, sort=filters["sort"], order=filters["order"], sortable_fields=sortable),
        render_sort_header("排版次数", "format_total", path="/admin/wps/users", filters=filters, sort=filters["sort"], order=filters["order"], sortable_fields=sortable),
        render_sort_header("版本", "app_version", path="/admin/wps/users", filters=filters, sort=filters["sort"], order=filters["order"], sortable_fields=sortable),
        "<th>详情</th>",
    ))
    body = f"""<section class="panel"><div class="panel-head"><div><h2>历史设备档案（只读）</h2><p>这是已退役账号设备历史，不参与现行机器码统计。IP 属地仅为估算；列表不展示公网 IP。</p></div></div>{_filters('/admin/wps/users', filters, online=True, version=True, region=True, dates=True, placeholder='搜索机器码')}<div class="table-wrap"><table><thead><tr>{headers}</tr></thead><tbody>{''.join(rows) or '<tr><td colspan="7"><div class="empty">暂无 WPS 设备身份</div></td></tr>'}</tbody></table></div>{_pager('/admin/wps/users', result, filters)}</section><div id="wps-user-drawer-root" hidden></div>"""
    return render_admin_shell(title="历史账号设备（只读）", active_module="wps", active_page="users", body=body, csrf_input=csrf_input, service_status=_service_status())


def render_wps_machines_page(
    *, result: Mapping[str, object], filters: Mapping[str, object],
    csrf_input: str,
) -> str:
    """Canonical machine-code registry; no account-level detail or credentials."""
    rows = []
    for item in result.get("rows", []):
        rows.append(
            "<tr><td>" + _escape(item.get("machine_code", "")) +
            "</td><td>" + _escape(item.get("device_name", "")) +
            "</td><td>" + _escape(item.get("platform", "")) +
            "</td><td>" + _escape(item.get("app_version", "")) +
            "</td><td>" + _time(item.get("first_seen_at")) +
            "</td><td>" + _time(item.get("last_seen_at")) +
            "</td><td>" + str(int(item.get("seen_count", 0))) +
            "</td></tr>"
        )
    body = (
        '<section class="panel"><div class="panel-head"><div>'
        '<h2>设备身份</h2><p>现行机器码登记目录，仅记录设备标签、版本与访问次数。'
        '机器码不是身份凭据，不显示或继承历史账号、通知和权限。</p>'
        '</div></div>'
        '<p class="page-description"><a href="/admin/wps/users">查看历史账号设备档案（只读）</a></p>'
        '<form class="filter-form" method="get" action="/admin/wps/machines">'
        '<label>关键词<input name="q" placeholder="搜索机器码或设备名称" value="' +
        _escape(filters.get("q", "")) + '"></label>'
        '<label>版本<input name="version" placeholder="客户端版本" value="' +
        _escape(filters.get("version", "")) + '"></label>'
        '<button class="button primary" type="submit">查询</button>'
        '<a class="button" href="/admin/wps/machines">清除</a></form>'
        '<div class="table-wrap"><table><thead><tr>'
        '<th>机器码</th><th>设备名称</th><th>平台</th><th>客户端版本</th>'
        '<th>首次登记</th><th>最近登记</th><th>次数</th>'
        '</tr></thead><tbody>' +
        ("".join(rows) or '<tr><td colspan="7">暂无机器码记录</td></tr>') +
        '</tbody></table></div>' +
        _pager("/admin/wps/machines", result, filters) +
        '</section>'
    )
    return render_admin_shell(
        title="WPS 机器码登记", active_module="wps", active_page="machines",
        body=body, csrf_input=csrf_input, service_status=_service_status(),
    )


def render_wps_devices_page(
    *,
    result: Mapping[str, object],
    filters: Mapping[str, object],
    csrf_input: str,
    mutations_enabled: bool = False,
) -> str:
    """Keep the old device URL as a compatibility rendering of user identities."""
    return render_wps_users_page(
        result=result,
        filters=filters,
        csrf_input=csrf_input,
        mutations_enabled=mutations_enabled,
    )


_DIAGNOSTICS_URL = "/admin/wps/tasks?view=diagnostics"
_DIAGNOSTIC_OUTCOMES = {"failed": "失败", "unknown": "结果待确认"}
_DIAGNOSTIC_RECOVERY = {"rolled_back": "已回滚", "no_transaction": "未找到事务", "recovery_required": "需核对恢复状态"}
_DIAGNOSTIC_TRANSACTION = {"preparing": "准备中", "conversion_pending": "等待转换", "prepared": "已准备",
                           "commit_started": "提交中", "committed": "已提交"}
_DIAGNOSTIC_REASONS = {
    "WPS_FORMAT_BUSY": "已有排版事务占用",
    "WPS_COMMAND_BUSY": "已有排版命令占用",
    "WPS_HOST_CONTEXT_REPLACED": "命令未送达",
    "WPS_HOST_OUTCOME_UNKNOWN": "命令已送达，未收到结果",
    "WPS_TRANSACTION_RECOVERY_REQUIRED": "事务恢复状态需核对",
    "WPS_LEGACY_UPGRADE_TARGET_EXISTS": "旧格式转换目标文件已存在",
}
_DIAGNOSTIC_CAUSES = {
    "PermissionError": "访问被系统拒绝",
    "FileNotFoundError": "步骤所需文件不存在",
    "BadZipFile": "文件无法作为 ZIP 容器读取",
    "DocxIntegrityError": "DOCX 结构完整性校验未通过",
    "PackageNotFoundError": "文档包无法找到或打开",
    "XMLSyntaxError": "XML 解析失败",
    "TimeoutError": "操作超时",
    "ConnectionResetError": "连接被重置",
}


def _diagnostic_reason(report: Mapping[str, object]) -> str:
    return (
        _DIAGNOSTIC_REASONS.get(str(report.get("error_code")))
        or _DIAGNOSTIC_CAUSES.get(str(report.get("error_type")))
        or "待核实"
    )


def _diagnostic_download(report: Mapping[str, object]) -> str:
    return _DIAGNOSTICS_URL + "&" + urlencode({"diagnostic_id": str(report["diagnostic_id"])})


def _diagnostic_panel(report: Mapping[str, object]) -> str:
    fields = (
        ("失败阶段", PHASES[report["stage"]]),
        ("原因", _diagnostic_reason(report)),
        ("异常类型", report.get("error_type")),
        ("事务状态", _DIAGNOSTIC_TRANSACTION.get(str(report.get("transaction_state")))),
        ("恢复结果", _DIAGNOSTIC_RECOVERY.get(str(report.get("recovery")))),
        ("WPS 版本", report.get("wps_version")),
    )
    cells = "".join(f'<div><span>{label}</span><b>{_escape(value)}</b></div>' for label, value in fields if value)
    return (
        '<section class="panel"><div class="panel-head"><h2>失败诊断</h2>'
        f'<a class="button" href="{_escape(_diagnostic_download(report))}">下载 JSON</a></div>'
        f'<div class="panel-body"><div class="details-grid">{cells}</div></div></section>'
    )


def render_wps_diagnostics_page(*, rows, has_next, filters, page, csrf_input) -> str:
    """Display bounded, client-reported failure summaries with HTML escaping."""
    def select_options(key, choices):
        return "".join(
            f'<option value="{_escape(value)}"{(" selected" if filters[key] == value else "")}>'
            f'{_escape(label)}</option>'
            for value, label in (("", "全部"), *choices.items())
        )

    def input_control(key, caption, input_type="text"):
        return (
            f'<label for="diagnostic-{key}">{caption}</label>'
            f'<input id="diagnostic-{key}" name="{key}" type="{input_type}" value="{_escape(filters[key])}">'
        )

    def page_link(number, caption):
        href = "/admin/wps/tasks?" + urlencode(dict(filters, view="diagnostics", page=number))
        return f'<a class="button" href="{_escape(href)}">{caption}</a>'

    items = []
    for row in rows:
        state = _DIAGNOSTIC_OUTCOMES[row["outcome"]]
        reason = _diagnostic_reason(row)
        if row.get("recovery"):
            reason += " · " + _DIAGNOSTIC_RECOVERY[row["recovery"]]
        items.append(
            f'<tr><td>{_escape(_time(row["received_at"]))}</td>'
            f'<th scope="row">{_escape(row["request_id"])}</th>'
            f'<td>{_escape(row["app_version"])}</td><td>{_escape(state)}</td>'
            f'<td>{_escape(PHASES[row["stage"]])}</td>'
            f'<td>{_escape(reason)}</td>'
            f'<td><a href="{_escape(_diagnostic_download(row))}" '
            f'aria-label="{_escape(row["request_id"])} 下载 JSON">下载 JSON</a></td></tr>'
        )
    table_rows = "".join(items) or '<tr><td colspan="7" class="empty">暂无诊断摘要</td></tr>'
    pager = (page_link(page - 1, "上一页") if page > 1 else "") + (page_link(page + 1, "下一页") if has_next else "")
    body = f"""
    <section class="panel">
    <search><form class="filters" method="get" action="/admin/wps/tasks">
    <input type="hidden" name="view" value="diagnostics">
    <label for="diagnostic-outcome">状态</label>
    <select id="diagnostic-outcome" name="outcome">{select_options("outcome", _DIAGNOSTIC_OUTCOMES)}</select>
    <label for="diagnostic-stage">阶段</label>
    <select id="diagnostic-stage" name="stage">{select_options("stage", PHASES)}</select>
    {input_control("version", "插件版本")}
    {input_control("start_date", "接收起日", "date")}{input_control("end_date", "接收止日", "date")}
    <button class="button" type="submit">筛选</button>
    <a class="button" href="/admin/wps/tasks">返回排版任务</a>
    </form></search>
    <div class="table-wrap" role="region" aria-labelledby="admin-page-title" tabindex="0"><table><thead><tr>
    <th scope="col">接收时间</th><th scope="col">请求编号</th><th scope="col">插件版本</th>
    <th scope="col">状态</th><th scope="col">阶段</th><th scope="col">原因与恢复</th><th scope="col">操作</th>
    </tr></thead><tbody>{table_rows}</tbody></table></div>
    <nav class="pagination" aria-label="诊断分页">{pager}</nav></section>
    """
    return render_admin_shell(title="失败诊断", active_module="wps", active_page="tasks", body=body,
                              csrf_input=csrf_input, service_status=_service_status(), show_title_context=False)


def render_wps_tasks_page(*, result: Mapping[str, object] | None = None, filters: Mapping[str, object], csrf_input: str, detail: Mapping[str, object] | None = None, drawer: bool = False) -> str:
    """Render the paged WPS formatting request list."""
    if detail:
        details = (
            ("请求编号", detail.get("request_id") or "-"),
            ("设备名称", detail.get("device_name") or "-"),
            ("机器码", detail.get("machine_code") or "-"),
            ("请求时间", _time(detail.get("requested_at"))),
            ("完成时间", _time(detail.get("finished_at"))),
            ("记录来源", _source_label(detail.get("record_source"))),
            ("排版类型", _command_label(detail.get("command"))),
            ("状态", _status(detail.get("status"))[0]),
            ("耗时", _duration(detail.get("duration_ms"))),
            ("段落数", _paragraph_count(detail.get("paragraph_count"))),
            ("错误码", detail.get("error_code") or "-"),
            ("插件版本", detail.get("app_version") or "-"),
        )
        detail_fields = "".join(
            f'<div><span>{_escape(label)}</span><b>{_escape(value)}</b></div>'
            for label, value in details
        )
        content = (
            f'<section class="panel"><div class="panel-head"><div><h2>{_escape(detail.get("document_name") or "未命名文件")}</h2>'
            f'<p>{_time(detail.get("requested_at"))} · {_escape(_command_label(detail.get("command")))}</p></div></div>'
            f'<div class="panel-body"><div class="details-grid">{detail_fields}</div></div></section>'
        )
        diagnostic = detail.get("diagnostic")
        if diagnostic:
            content += _diagnostic_panel(diagnostic)
        elif detail.get("diagnostic_unavailable"):
            content += '<p class="panel-body">诊断暂时无法读取。</p>'
        if drawer:
            return (
                '<div class="admin-drawer-overlay" data-admin-drawer-overlay><aside class="admin-detail-drawer" '
                'data-admin-drawer-panel role="dialog" aria-modal="true" aria-label="WPS 排版任务详情" tabindex="-1">'
                '<header class="admin-drawer-header"><h2>排版任务详情</h2>'
                f'<a class="admin-drawer-close" href="{_escape(_wps_task_url(filters))}" data-admin-drawer-close aria-label="关闭">×</a></header>'
                f'<div class="admin-drawer-scroll">{content}</div></aside></div>'
            )
        return render_admin_shell(title="WPS 排版任务详情", active_module="wps", active_page="tasks", body=content, csrf_input=csrf_input, service_status=_service_status())
    result = result or {"rows": [], "page": 1, "page_size": 20, "total": 0}
    active_filters = {
        **filters,
        "sort": str(filters.get("sort") or "requested_at"),
        "order": str(filters.get("order") or "desc"),
    }
    rows = []
    for row in result.get("rows", []):
        label, class_name = _status(row.get("status"))
        request_id = str(row.get("request_id") or "")
        detail_url = _wps_task_url(active_filters, request_id=request_id)
        drawer_url = _wps_task_url(active_filters, request_id=request_id, drawer=True)
        rows.append(
            f'<tr><td>{_escape(request_id or "-")}</td><td>{_time(row.get("requested_at"))}</td>'
            f'<td>{_time(row.get("finished_at"))}</td><td>{_escape(_machine_code(row))}</td>'
            f'<td class="cell-file">{_escape(row.get("document_name") or "未命名文件")}</td>'
            f'<td>{_escape(_command_label(row.get("command")))}</td><td>{render_status_tag(label, class_name)}</td>'
            f'<td>{_duration(row.get("duration_ms"))}</td><td>{_paragraph_count(row.get("paragraph_count"))}</td>'
            f'<td>{_escape(row.get("app_version") or "-")}</td><td>{_escape(row.get("error_code") or "-")}</td>'
            f'<td>{_escape(_source_label(row.get("record_source")))}</td>'
            f'<td><a class="button table-action" href="{_escape(detail_url)}" data-task-drawer-url="{_escape(drawer_url)}" data-drawer-root="#wps-task-drawer-root">详情</a></td></tr>'
        )
    sortable = {"requested_at": "r.requested_at", "document_name": "r.document_name", "command": "r.command", "status": "r.status", "duration_ms": "r.duration_ms", "paragraph_count": "r.paragraph_count", "app_version": "r.app_version"}
    headers = "".join((
        "<th>请求编号</th>",
        render_sort_header("请求时间", "requested_at", path="/admin/wps/tasks", filters=active_filters, sort=active_filters["sort"], order=active_filters["order"], sortable_fields=sortable),
        "<th>完成时间</th>",
        "<th>机器码</th>",
        render_sort_header("文件名", "document_name", path="/admin/wps/tasks", filters=active_filters, sort=active_filters["sort"], order=active_filters["order"], sortable_fields=sortable),
        render_sort_header("类型", "command", path="/admin/wps/tasks", filters=active_filters, sort=active_filters["sort"], order=active_filters["order"], sortable_fields=sortable),
        render_sort_header("状态", "status", path="/admin/wps/tasks", filters=active_filters, sort=active_filters["sort"], order=active_filters["order"], sortable_fields=sortable),
        render_sort_header("耗时", "duration_ms", path="/admin/wps/tasks", filters=active_filters, sort=active_filters["sort"], order=active_filters["order"], sortable_fields=sortable),
        render_sort_header("段落数", "paragraph_count", path="/admin/wps/tasks", filters=active_filters, sort=active_filters["sort"], order=active_filters["order"], sortable_fields=sortable),
        render_sort_header("版本", "app_version", path="/admin/wps/tasks", filters=active_filters, sort=active_filters["sort"], order=active_filters["order"], sortable_fields=sortable),
        "<th>错误码</th>",
        "<th>来源</th>",
        "<th>详情</th>",
    ))
    scoped = bool(active_filters.get("user_id") or active_filters.get("device_id"))
    scope_note = ('<div class="page-scope"><span>正在查看指定身份的任务记录</span><a href="/admin/wps/tasks">查看全部任务</a></div>') if scoped else ""
    body = f"""<section class="panel"><div class="panel-head"><div><h2>插件排版记录</h2><p>文件名、耗时、段落数与结果统一在此管理；记录仅作后台诊断，不改变原始文档。</p></div><a class="button" href="{_DIAGNOSTICS_URL}">失败诊断</a></div>{scope_note}{_filters('/admin/wps/tasks', active_filters, version=True, request_status=True, source=True, command=True, dates=True, placeholder='搜索文件名或机器码')}<div class="table-wrap"><table><thead><tr>{headers}</tr></thead><tbody>{''.join(rows) or '<tr><td colspan="13"><div class="empty">暂无 WPS 排版任务</div></td></tr>'}</tbody></table></div>{_pager('/admin/wps/tasks', result, active_filters)}</section><div id="wps-task-drawer-root" hidden></div>"""
    return render_admin_shell(title="WPS 排版任务", active_module="wps", active_page="tasks", body=body, csrf_input=csrf_input, service_status=_service_status())


def _user_overview(detail: Mapping[str, object]) -> str:
    """Render account usage facts without repeating the identity header."""
    summary = dict(detail.get("summary") or {})
    completed = int(summary.get("format_success", 0) or 0) + int(summary.get("format_failed", 0) or 0)
    success_rate = "-" if not completed else f"{int(summary.get('format_success', 0) or 0) / completed * 100:.1f}%"
    user_id = (detail.get("user") or {}).get("id") if isinstance(detail.get("user"), Mapping) else ""
    device_id = (detail.get("current_device") or {}).get("id") if isinstance(detail.get("current_device"), Mapping) else ""
    task_url = "/admin/wps/tasks?" + urlencode({key: value for key, value in (("user_id", user_id), ("device_id", device_id)) if value})
    return f"""<section class="panel"><div class="panel-head"><div><h2>使用概览</h2><p>这里仅提供身份使用统计；完整排版记录、耗时和错误统一进入 WPS 排版任务。</p></div><a class="button" href="{_escape(task_url)}">查看该身份排版记录</a></div><div class="metric-grid"><div class="metric"><b>{int(summary.get('format_total', 0) or 0)}</b><span>排版次数</span></div><div class="metric good"><b>{success_rate}</b><span>成功率</span></div><div class="metric bad"><b>{int(summary.get('format_failed', 0) or 0)}</b><span>失败次数</span></div><div class="metric"><b>{int(summary.get('format_pending', 0) or 0)}</b><span>待回报</span></div><div class="metric"><b>{_duration(summary.get('average_duration_ms'))}</b><span>平均耗时</span></div></div></section>"""


def _user_drawer_summary(
    detail: Mapping[str, object], *, csrf_input: str, mutations_enabled: bool
) -> str:
    """Render the single six-field WPS identity summary shared by page and drawer."""
    user = dict(detail.get("user") or {})
    device = dict(detail.get("current_device") or {})
    status_value = (
        "disabled"
        if str(user.get("status") or "") == "disabled" or str(device.get("status") or "") == "disabled"
        else "online" if device.get("online") else "offline"
    )
    status_label, status_class = _status(status_value)
    machine_code = str(device.get("machine_code") or "-")
    metadata = [
        ("IP归属地（估算）", _ip_location(device)),
        ("首次使用", _time(device.get("created_at") or user.get("created_at"))),
        ("最后在线", _time(device.get("last_seen_at"))),
        ("插件版本", device.get("app_version") or "-"),
    ]
    meta_html = "".join(
        f'<div><span>{_escape(label)}</span><b>{_escape(value)}</b></div>'
        for label, value in metadata
    )
    return f"""<section class="user-summary"><div class="user-summary-top"><div class="user-identity"><div class="user-avatar" aria-hidden="true">D</div><div><h3>{_escape(machine_code)}</h3><span class="status-tag {status_class}">{status_label}</span></div></div></div><div class="user-summary-meta">{meta_html}</div></section>"""


def _render_user_drawer(
    *,
    detail: Mapping[str, object],
    tab_links: str,
    content: str,
    csrf_input: str,
    mutations_enabled: bool,
) -> str:
    """Return the same detail data as a right-side dialog fragment for the user list."""
    return f"""<div class="user-drawer-overlay" data-user-drawer-overlay><aside class="user-detail-drawer" data-user-detail-drawer role="dialog" aria-modal="true" aria-labelledby="user-detail-title" tabindex="-1"><header class="user-drawer-header"><h2 id="user-detail-title">WPS 用户详情</h2><a class="user-drawer-close" href="/admin/wps/users" data-user-drawer-close aria-label="关闭用户详情">×</a></header><div class="user-drawer-scroll">{_user_drawer_summary(detail, csrf_input=csrf_input, mutations_enabled=mutations_enabled)}<nav class="drawer-tabs" aria-label="用户详情标签">{tab_links}</nav><div class="drawer-content">{content}</div></div></aside></div>"""


def render_wps_user_page(
    *,
    detail: Mapping[str, object],
    tab: str,
    result: Mapping[str, object] | None,
    filters: Mapping[str, object],
    csrf_input: str,
    audit_result: Mapping[str, object] | None = None,
    mutations_enabled: bool = False,
    drawer: bool = False,
) -> str:
    """Render a user page normally or as a progressively loaded detail drawer."""
    if tab in {"logs", "security"}:
        tab = "manage"
    if tab not in {"overview", "tasks", "devices", "manage"}:
        tab = "overview"
    user = dict(detail["user"])
    user_id = user.get("id")
    current_device = dict(detail.get("current_device") or {})
    device_id = current_device.get("id") or ""
    if tab == "devices":
        content = _user_devices_tab(
            str(user_id or ""),
            result or {},
            filters,
            csrf_input=csrf_input,
            mutations_enabled=mutations_enabled,
        )
    elif tab == "tasks":
        content = _user_tasks_tab(str(user_id or ""), result or {}, filters, device_id=device_id)
    elif tab == "manage":
        content = _user_manage_tab(
            user,
            device=dict(detail.get("current_device") or {}),
            audit_result=audit_result or {},
            filters=filters,
            csrf_input=csrf_input,
            mutations_enabled=mutations_enabled,
        )
    else:
        content = _user_overview(detail)
    if drawer:
        return _render_user_drawer(
            detail=detail,
            tab_links=_user_tabs(user_id, tab, drawer=True, device_id=device_id),
            content=content,
            csrf_input=csrf_input,
            mutations_enabled=mutations_enabled,
        )
    body = f"""<section class="panel"><div class="panel-head"><div><h2>WPS 机器身份</h2><p>设备状态归“设备与状态”，账号管理归“账号与通知”；排版明细归任务中心。</p></div><a class="button" href="/admin/wps/users">返回用户管理</a></div>{_user_drawer_summary(detail, csrf_input=csrf_input, mutations_enabled=mutations_enabled)}<nav class="tabs" aria-label="用户详情标签">{_user_tabs(user_id, tab, drawer=False, device_id=device_id)}</nav><div class="panel-body">{content}</div></section>"""
    return render_admin_shell(title="WPS 用户详情", active_module="wps", active_page="users", body=body, csrf_input=csrf_input, service_status=_service_status())


def _user_devices_tab(
    user_id: str,
    result: Mapping[str, object],
    filters: Mapping[str, object],
    *,
    csrf_input: str,
    mutations_enabled: bool,
) -> str:
    rows = []
    for row in result.get("rows", []):
        identity = "disabled" if row.get("status") == "disabled" else "online" if row.get("online") else "offline"
        label, class_name = _status(identity)
        action = (
            _status_form(
                resource="devices",
                resource_id=row.get("id"),
                current_status=row.get("status"),
                csrf_input=csrf_input,
            )
            if mutations_enabled
            else ""
        )
        rows.append(
            f'<tr><td>{_escape(row.get("device_name") or row.get("id") or "-")}</td><td>{_escape(row.get("platform", "-") or "-")}</td><td>{_escape(row.get("last_ip", "-") or "-")}</td><td>{render_status_tag(label, class_name)}</td><td>{action or "-"}</td></tr>'
        )
    filters = {**filters, "q": "", "status": "", "version": "", "sort": "", "order": ""}
    path = _user_url(user_id)
    empty = '<tr><td colspan="5"><div class="empty">暂无设备</div></td></tr>'
    pager = _pager(path, result, {**filters, "tab": "devices"})
    return f'<div class="table-wrap"><table><thead><tr><th>设备</th><th>平台</th><th>公网 IP</th><th>状态</th><th>操作</th></tr></thead><tbody>{"".join(rows) or empty}</tbody></table></div>{pager}'


def _user_tasks_tab(user_id: str, result: Mapping[str, object], filters: Mapping[str, object], *, device_id: object = "") -> str:
    """Legacy user-task tab directs to its unique canonical list owner."""
    href = "/admin/wps/tasks?" + urlencode({key: value for key, value in (("user_id", user_id), ("device_id", device_id)) if value})
    return ('<div class="panel-body"><p class="hint">排版记录现已集中在 WPS 排版任务中，'
            '可统一筛选、排序并查看耗时、段落数和错误详情。</p>'
            f'<p><a class="button primary" href="{_escape(href)}">查看该用户排版记录</a></p></div>')


def _user_audit_logs_tab(
    user_id: str,
    result: Mapping[str, object],
    filters: Mapping[str, object],
) -> str:
    """Render only persisted, non-sensitive administrator audit entries."""
    rows = []
    for row in result.get("rows", []):
        result_label, result_class = _status(row.get("result"))
        rows.append(
            f'<tr><td>{_time(row.get("created_at"))}</td><td>{_escape(_audit_event_label(row.get("event")))}</td><td><span class="status-tag {result_class}">{_escape(result_label)}</span></td><td>{_escape(row.get("error_code", "-") or "-")}</td><td>{_escape(row.get("actor_type", "-") or "-")}</td></tr>'
        )
    filters = {**filters, "q": "", "status": "", "online": "", "version": ""}
    pager = _pager(
        _user_url(user_id),
        result,
        {**filters, "tab": "manage"},
    )
    empty = '<tr><td colspan="5"><div class="empty">暂无管理员审计记录</div></td></tr>'
    return f'<div class="panel-body"><p class="hint">这里只显示数据库中真实存在的管理员审计事实，不显示密码、会话令牌或完整请求内容。</p></div><div class="table-wrap"><table><thead><tr><th>时间</th><th>事件</th><th>结果</th><th>错误码</th><th>授权上下文</th></tr></thead><tbody>{"".join(rows) or empty}</tbody></table></div>{pager}'


def _user_security_tab(
    user: Mapping[str, object],
    *,
    device: Mapping[str, object] | None = None,
    csrf_input: str,
    mutations_enabled: bool,
) -> str:
    """Render account operations only; device status belongs to the device tab."""
    user_id = _escape(user.get("id"))
    confirmation_username = _escape(user.get("username", ""))
    if not mutations_enabled:
        return '<div class="panel-body"><p class="hint">WPS 管理写操作尚未启用。服务端门禁关闭时页面不显示写操作，直接提交也会被拒绝。</p></div>'
    user_status = _status_form(
        resource="users",
        resource_id=user.get("id"),
        current_status=user.get("status"),
        csrf_input=csrf_input,
    )
    account_actions = f'''<section class="mutation-card"><h3>账号状态</h3><p class="hint">停用账号会撤销当前登录会话；恢复后可重新登录。</p>{user_status}</section>
<section class="mutation-card"><h3>兼容账号密码重置</h3><p class="hint">该操作沿用现有密码校验、管理员审计和 CSRF 边界。</p><form class="mutation-form" method="post" action="/admin/wps/users/{user_id}/password">{csrf_input}<label>新密码<input type="password" name="password" autocomplete="new-password" required></label><label>确认密码<input type="password" name="password_confirmation" autocomplete="new-password" required></label><button class="button" type="submit">重置密码</button></form></section>
<section class="mutation-card danger-card"><h3>删除账号</h3><p class="hint">彻底删除账号及其管理记录。请输入用户名 <strong>{confirmation_username}</strong> 完成目标身份确认。</p><form class="mutation-form" method="post" action="/admin/wps/users/{user_id}/delete" data-confirm="此操作会永久删除 WPS 账号及其记录，确定继续吗？">{csrf_input}<label>确认用户名<input type="text" name="confirmation_username" autocomplete="off" required></label><button class="button danger" type="submit">删除账号</button></form></section>'''
    return f'''<div class="mutation-stack">
{account_actions}
<section class="mutation-card"><h3>发送通知</h3><p class="hint">通知按机器身份送达，任务窗格只按纯文本展示。标题、正文和级别会在服务端校验，审计只记录发送事实，不记录正文。</p><form class="mutation-form notification-form" method="post" action="/admin/wps/users/{user_id}/notifications">{csrf_input}<label>标题<input type="text" name="title" maxlength="120" autocomplete="off" required></label><label>级别<select name="level"><option value="info">提示</option><option value="warning">注意</option><option value="error">重要</option></select></label><label class="notification-body">正文<textarea name="body" maxlength="2000" rows="5" required></textarea></label><button class="button primary" type="submit">发送通知</button></form></section>
</div>'''


def _user_manage_tab(
    user: Mapping[str, object],
    *,
    device: Mapping[str, object] | None,
    audit_result: Mapping[str, object],
    filters: Mapping[str, object],
    csrf_input: str,
    mutations_enabled: bool,
) -> str:
    """Combine existing account operations and persisted audit rows in one tab."""
    controls = _user_security_tab(
        user,
        device=device,
        csrf_input=csrf_input,
        mutations_enabled=mutations_enabled,
    )
    audit = _user_audit_logs_tab(str(user.get("id") or ""), audit_result, filters)
    return (
        f'{controls}<section class="panel"><div class="panel-head"><div><h3>管理员审计</h3>'
        '<p>仅展示持久化的管理事件，不包含密码、会话令牌或通知正文。</p></div></div>'
        f'{audit}</section>'
    )
