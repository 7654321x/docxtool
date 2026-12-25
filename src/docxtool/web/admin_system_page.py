"""Server-rendered read-only server monitoring page."""

from __future__ import annotations

import html
from collections.abc import Mapping

from .admin_shell import render_admin_shell, render_status_tag


def _escape(value: object) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _bytes(value: object) -> str:
    if value is None:
        return "未知"
    size = max(0, int(value))
    if size >= 1024 ** 3:
        return f"{size / (1024 ** 3):.2f} GB"
    if size >= 1024 ** 2:
        return f"{size / (1024 ** 2):.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size} B"


def _count(value: object) -> str:
    return "未知" if value is None else str(int(value))


def _percent(value: object) -> str:
    return "未知" if value is None else f"{float(value):.1f}%"


def _duration(value: object) -> str:
    if value is None:
        return "未知"
    seconds = max(0, int(value))
    days, remainder = divmod(seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, seconds = divmod(remainder, 60)
    if days:
        return f"{days} 天 {hours} 小时"
    if hours:
        return f"{hours} 小时 {minutes} 分钟"
    if minutes:
        return f"{minutes} 分钟 {seconds} 秒"
    return f"{seconds} 秒"


def _state(value: object) -> str:
    if value is True:
        return render_status_tag("正常", "good")
    if value is False:
        return render_status_tag("异常", "bad")
    return render_status_tag("未知", "info")


def render_admin_system_page(*, metrics: Mapping[str, object], csrf_input: str) -> str:
    resources = dict(metrics.get("resources") or {})
    services = dict(metrics.get("services") or {})
    workers = dict(metrics.get("workers") or {})
    queue = dict(metrics.get("queue") or {})
    storage = dict(metrics.get("storage") or {})
    runtime = dict(metrics.get("runtime") or {})

    cpu_cores = resources.get("cpu_cores")
    cpu_note = f"{_count(cpu_cores)} 核" if cpu_cores is not None else "核心数未知"
    memory_note = (
        f"{_bytes(resources.get('memory_used_bytes'))} / {_bytes(resources.get('memory_total_bytes'))}"
    )
    disk_note = (
        f"已用 {_bytes(resources.get('disk_used_bytes'))} / {_bytes(resources.get('disk_total_bytes'))}"
    )
    resource_cards = (
        ("CPU 使用率", _percent(resources.get("cpu_percent")), cpu_note),
        ("内存使用率", _percent(resources.get("memory_percent")), memory_note),
        ("磁盘使用率", _percent(resources.get("disk_percent")), f"{disk_note} · 剩余 {_bytes(resources.get('disk_free_bytes'))}"),
        ("服务运行时间", _duration(runtime.get("uptime_seconds")), f"启动于 {runtime.get('started_at') or '未知'}"),
    )
    cards = "".join(
        f'<div class="metric"><b>{_escape(value)}</b><span>{_escape(label)}</span><small>{_escape(note)}</small></div>'
        for label, value, note in resource_cards
    )

    service_rows = (
        ("Web 数据库", services.get("web_database")),
        ("WPS 数据库", services.get("wps_database")),
        ("WPS 格式配置", services.get("wps_format_config")),
        ("输出目录", services.get("output_directory")),
        ("日志目录", services.get("log_directory")),
        ("托管容量", services.get("storage_capacity")),
        ("磁盘剩余空间", services.get("storage_free_space")),
    )
    service_html = "".join(
        f"<tr><td>{_escape(label)}</td><td>{_state(value)}</td></tr>"
        for label, value in service_rows
    )

    worker_value = (
        f"{_count(workers.get('alive_count'))} / {_count(workers.get('expected_count'))}"
    )
    queue_rows = (
        ("工作线程", worker_value, _state(workers.get("ok"))),
        ("等待任务", _count(queue.get("queued")), ""),
        ("正在处理", _count(queue.get("processing")), ""),
        ("最大队列容量", _count(queue.get("capacity")), ""),
        ("队列占用率", _percent(queue.get("utilization_percent")), ""),
        ("进程内存 RSS", _bytes(resources.get("process_rss_bytes")), ""),
    )
    queue_html = "".join(
        f"<tr><td>{_escape(label)}</td><td>{_escape(value)}</td><td>{state}</td></tr>"
        for label, value, state in queue_rows
    )

    storage_rows = (
        ("Web SQLite", storage.get("web_database_bytes")),
        ("Web SQLite WAL", storage.get("web_database_wal_bytes")),
        ("WPS SQLite", storage.get("wps_database_bytes")),
        ("WPS SQLite WAL", storage.get("wps_database_wal_bytes")),
        ("日志目录", storage.get("log_directory_bytes")),
        ("文件托管存储", storage.get("file_storage_bytes")),
    )
    storage_html = "".join(
        f"<tr><td>{_escape(label)}</td><td>{_escape(_bytes(value))}</td></tr>"
        for label, value in storage_rows
    )

    runtime_rows = (
        ("当前版本", runtime.get("version")),
        ("构建版本", runtime.get("build_version")),
        ("Git 修订", runtime.get("git_revision")),
        ("启动时间", runtime.get("started_at")),
        ("采集时间", metrics.get("collected_at")),
    )
    runtime_html = "".join(
        f"<tr><td>{_escape(label)}</td><td>{_escape(value if value is not None else '未知')}</td></tr>"
        for label, value in runtime_rows
    )

    notices = []
    if metrics.get("collection_error"):
        notices.append(
            '<div class="insight-callout warning" role="status"><div><b>指标采集暂时不可用</b>'
            '<span>无法取得的项目显示为未知，不代表数值为零。</span></div></div>'
        )
    if metrics.get("readiness_ok") is False:
        notices.append(
            '<div class="insight-callout bad" role="status"><div><b>服务检查未全部通过</b>'
            '<span>请检查下方数据库、配置、工作线程及存储状态。</span></div></div>'
        )
    notice_html = f'<div class="insight-stack">{"".join(notices)}</div>' if notices else ""

    service_status = {
        key: services[key]
        for key in ("web_database", "wps_database")
        if isinstance(services.get(key), bool)
    }
    body = f"""<div class="metric-grid">{cards}</div>
{notice_html}
<div class="dashboard-grid">
<section class="panel"><div class="panel-head"><div><h2>服务健康</h2></div></div><div class="table-wrap"><table><thead><tr><th>服务</th><th>状态</th></tr></thead><tbody>{service_html}</tbody></table></div></section>
<section class="panel"><div class="panel-head"><div><h2>工作线程与任务队列</h2></div></div><div class="table-wrap"><table><thead><tr><th>指标</th><th>当前值</th><th>状态</th></tr></thead><tbody>{queue_html}</tbody></table></div></section>
</div>
<section class="panel"><div class="panel-head"><div><h2>数据库与存储</h2></div></div><div class="table-wrap"><table><thead><tr><th>存储项目</th><th>占用</th></tr></thead><tbody>{storage_html}</tbody></table></div></section>
<section class="panel"><div class="panel-head"><div><h2>运行信息</h2></div></div><div class="table-wrap"><table><thead><tr><th>项目</th><th>信息</th></tr></thead><tbody>{runtime_html}</tbody></table></div></section>"""
    return render_admin_shell(
        title="服务器监控",
        active_module="system",
        active_page="server",
        body=body,
        csrf_input=csrf_input,
        service_status=service_status,
    )
