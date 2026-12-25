"""Task result statistics persistence and monitor summaries."""

from __future__ import annotations

from collections.abc import Callable
import json
import logging
from threading import Lock

from docxtool.document.diagnostics import log_event


_LOGGER = logging.getLogger("docx_tool.web.task_statistics")


ERROR_STATUSES = ("error", "timeout", "failed", "interrupted", "expired")
_ERROR_FILTER = "status IN (" + ",".join("?" for _ in ERROR_STATUSES) + ")"
TASK_STATUSES = frozenset(("queued", "processing", "done", *ERROR_STATUSES))
WEB_TASK_SORT_FIELDS = {
    "created_at": "created_at",
    "filename": "filename",
    "format_mode": "format_mode",
    "status": "status",
    "duration_ms": "duration_ms",
    "paragraphs": "paragraphs",
}
WEB_IP_SORT_FIELDS = {
    "tasks": "c",
    "failed": "error",
    "last": "last",
    "status": "banned",
}


def _format_mode_from_options(processing_options: object) -> str:
    """Return only an explicitly persisted supported format mode."""
    try:
        value = json.loads(str(processing_options or ""))
    except (TypeError, ValueError) as exc:
        log_event(
            _LOGGER,
            logging.WARNING,
            "web.task.metadata.decode.failed",
            "任务处理元数据解析失败，格式模式使用默认值",
            module="web",
            component="task_statistics",
            fields={"stage": "task_format_mode_decode"},
            error=exc,
        )
        return ""
    request_meta = value.get("request_meta") if isinstance(value, dict) else None
    mode = str(request_meta.get("format_mode") or "").strip().lower() if isinstance(request_meta, dict) else ""
    return mode if mode in {"official", "paper"} else ""


def log_task_result(
    task_id,
    ip,
    ua,
    filename,
    file_size,
    doc_type,
    paragraphs,
    headings,
    body,
    duration_ms,
    status="done",
    error="",
    log_filename="",
    log_path="",
    output_dir="",
    output_filename="",
    output_path="",
    processing_options="",
    preset_id="",
    error_code="",
    error_message="",
    *,
    connect: Callable,
    sql_lock: Lock,
    now_func: Callable[[], str],
) -> None:
    """传入任务结果、连接工厂、锁和当前时间函数，写入 tasks 与 daily_stats 后返回 None。"""
    now = now_func()
    today = now[:10]
    format_mode = _format_mode_from_options(processing_options)
    done_count = 1 if status == "done" else 0
    error_count = 1 if status in ERROR_STATUSES else 0
    with sql_lock:
        conn = connect()
        try:
            previous = conn.execute("SELECT status, done_at FROM tasks WHERE id=?", (task_id,)).fetchone()
            if previous is not None and previous[0] == status and previous[1]:
                # Replaying an already committed terminal receipt must not
                # overwrite the original completion time or count it twice.
                return
            conn.execute(
                """INSERT INTO tasks (id,ip,ua,filename,file_size,doc_type,
                   paragraphs,headings,body,duration_ms,status,error,
                   log_filename,log_path,output_dir,output_filename,output_path,
                   client_ip,original_filename,safe_download_filename,input_size,
                   processing_options,preset_id,error_code,error_message,
                   format_mode,created_at,done_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                   ip=excluded.ip, ua=excluded.ua, filename=excluded.filename,
                   file_size=excluded.file_size, doc_type=excluded.doc_type,
                   paragraphs=excluded.paragraphs, headings=excluded.headings,
                   body=excluded.body, duration_ms=excluded.duration_ms,
                   status=excluded.status, error=excluded.error,
                   log_filename=excluded.log_filename, log_path=excluded.log_path,
                   output_dir=excluded.output_dir, output_filename=excluded.output_filename,
                   output_path=excluded.output_path,
                   client_ip=excluded.client_ip,
                   original_filename=excluded.original_filename,
                   safe_download_filename=excluded.safe_download_filename,
                   input_size=excluded.input_size,
                   processing_options=excluded.processing_options,
                   preset_id=excluded.preset_id,
                   error_code=excluded.error_code,
                   error_message=excluded.error_message,
                   format_mode=CASE WHEN excluded.format_mode IN ('official','paper') THEN excluded.format_mode ELSE tasks.format_mode END,
                   done_at=excluded.done_at""",
                (
                    task_id,
                    ip,
                    ua,
                    filename,
                    file_size,
                    doc_type,
                    paragraphs,
                    headings,
                    body,
                    duration_ms,
                    status,
                    error,
                    log_filename,
                    log_path,
                    output_dir,
                    output_filename,
                    output_path,
                    ip,
                    filename,
                    output_filename,
                    file_size,
                    processing_options,
                    preset_id,
                    error_code,
                    error_message,
                    format_mode,
                    now,
                    now,
                ),
            )
            conn.commit()  # Business truth is durable before optional statistics.
            try:
                _record_daily_statistics(conn, today, done_count, error_count, file_size, duration_ms)
                conn.commit()
            except Exception as exc:
                conn.rollback()
                log_event(_LOGGER, logging.ERROR, "task.statistics.persist.failed",
                          "任务结果已持久化，运营统计写入失败", module="web", component="statistics",
                          fields={"stage": "daily_statistics", "task_id": str(task_id)[:8]}, error=exc)
        finally:
            conn.close()


def _record_daily_statistics(conn, today, done_count, error_count, file_size, duration_ms):
    conn.execute(
        """INSERT INTO daily_stats (date,total,done,error,total_bytes,total_ms)
           VALUES (?,1,?,?,?,?)
           ON CONFLICT(date) DO UPDATE SET total=total+1,
           done=done+?, error=error+?, total_bytes=total_bytes+?, total_ms=total_ms+?""",
        (today, done_count, error_count, file_size, duration_ms,
         done_count, error_count, file_size, duration_ms),
    )
    conn.execute(
        """UPDATE daily_stats SET unique_ips=(
           SELECT COUNT(DISTINCT ip) FROM tasks WHERE date(created_at)=?)
           WHERE date=?""",
        (today, today),
    )


def get_task_statistics(
    query: dict | None = None,
    *,
    connect: Callable,
    sql_lock: Lock,
    normalize_query: Callable[[dict | None], dict],
    page_count: Callable[[int, int], int],
) -> dict:
    """传入查询参数、连接工厂、锁和分页函数，返回监控页使用的脱敏统计字典。"""
    query = normalize_query(query)
    recent_size = query["recent_size"]
    ip_size = query["ip_size"]
    task_clause, task_params = _task_where(query)
    ip_clause, ip_params = _ip_where(query)
    sort_column = WEB_TASK_SORT_FIELDS.get(str(query.get("sort") or "created_at"), "created_at")
    sort_order = "ASC" if query.get("order") == "asc" else "DESC"
    ip_sort_column = WEB_IP_SORT_FIELDS.get(str(query.get("ip_sort") or "last"), "last")
    done_clause = _append_condition(task_clause, "status='done'")
    with sql_lock:
        conn = connect()
        try:
            total = conn.execute(f"SELECT COUNT(*) as c FROM tasks{task_clause}", task_params).fetchone()["c"]
            done = conn.execute(
                f"SELECT COUNT(*) as c FROM tasks{done_clause}",
                task_params,
            ).fetchone()["c"]
            err = _count_error_tasks(conn, task_clause, task_params)
            ips = conn.execute(f"SELECT COUNT(DISTINCT ip) as c FROM tasks{task_clause}", task_params).fetchone()["c"]
            filtered_ips = conn.execute(
                f"SELECT COUNT(DISTINCT t.ip) as c FROM tasks t{ip_clause}", ip_params
            ).fetchone()["c"]
            tbytes = conn.execute(f"SELECT COALESCE(SUM(file_size),0) as c FROM tasks{task_clause}", task_params).fetchone()["c"]
            avg_p = conn.execute(
                f"SELECT AVG(paragraphs) as c FROM tasks{done_clause}",
                task_params,
            ).fetchone()["c"] or 0
            avg_ms = conn.execute(
                f"SELECT AVG(duration_ms) as c FROM tasks{done_clause}",
                task_params,
            ).fetchone()["c"] or 0
            recent_pages = page_count(total, recent_size)
            recent_page = min(query["recent_page"], recent_pages)
            recent_offset = (recent_page - 1) * recent_size
            ip_pages = page_count(filtered_ips, ip_size)
            ip_page = min(query["ip_page"], ip_pages)
            ip_offset = (ip_page - 1) * ip_size
            query["recent_page"] = recent_page
            query["ip_page"] = ip_page
            recent = conn.execute(
                f"SELECT * FROM tasks{task_clause} ORDER BY {sort_column} {sort_order}, id DESC LIMIT ? OFFSET ?",
                [*task_params, recent_size, recent_offset],
            ).fetchall()
            days = _load_daily_trend(conn)
            top_ips = _load_top_ips(conn, ip_size, ip_offset, ip_clause, ip_params, ip_sort_column, sort_order)
            banned = _load_banned_ips(conn, query)
        finally:
            conn.close()
    return _build_stats_payload(
        total,
        done,
        err,
        ips,
        filtered_ips,
        tbytes,
        avg_p,
        avg_ms,
        query,
        recent,
        recent_page,
        recent_size,
        recent_pages,
        days,
        top_ips,
        ip_page,
        ip_size,
        ip_pages,
        banned,
    )


def get_admin_task_detail(task_id: str, *, connect: Callable, sql_lock: Lock) -> dict:
    """Return only task metadata approved for the administrator detail drawer."""
    normalized_id = str(task_id or "").strip()[:128]
    if not normalized_id:
        return {}
    with sql_lock:
        conn = connect()
        try:
            row = conn.execute(
                """SELECT id,created_at,filename,format_mode,status,duration_ms,
                          paragraphs,error_code,doc_type,preset_id,processing_options,
                          COALESCE(NULLIF(client_ip,''),ip,'') AS client_ip,
                          web_device_id,ip_location
                   FROM tasks WHERE id=?""",
                (normalized_id,),
            ).fetchone()
        finally:
            conn.close()
    if row is None:
        return {}
    detail = dict(row)
    try:
        options = json.loads(str(detail.pop("processing_options", "") or "{}"))
    except (TypeError, ValueError) as exc:
        log_event(
            _LOGGER,
            logging.WARNING,
            "web.task.metadata.decode.failed",
            "任务详情处理元数据解析失败，相关模式信息使用默认值",
            module="web",
            component="task_statistics",
            fields={"stage": "task_detail_options_decode"},
            error=exc,
        )
        options = {}
    request_meta = options.get("request_meta") if isinstance(options, dict) else None
    detail["processing_mode"] = (
        str(request_meta.get("processing_mode") or "")
        if isinstance(request_meta, dict)
        else ""
    )
    return detail


def _task_where(query: dict) -> tuple[str, list[object]]:
    """Build a parameterized task filter for the new Web task and log pages."""
    clauses: list[str] = []
    params: list[object] = []
    search = str(query.get("task_q", "") or "").strip()[:80]
    status = str(query.get("task_status", "") or "").strip()[:20]
    format_mode = str(query.get("task_format_mode", "") or "").strip().lower()
    if search:
        pattern = f"%{search}%"
        clauses.append("(id LIKE ? OR filename LIKE ? OR COALESCE(NULLIF(client_ip,''),ip,'') LIKE ? OR web_device_id LIKE ? OR ip_location LIKE ?)")
        params.extend((pattern, pattern, pattern, pattern, pattern))
    if status == "errors":
        clauses.append(_ERROR_FILTER)
        params.extend(ERROR_STATUSES)
    elif status in TASK_STATUSES:
        clauses.append("status=?")
        params.append(status)
    if format_mode in {"official", "paper"}:
        clauses.append("format_mode=?")
        params.append(format_mode)
    elif format_mode == "unrecorded":
        clauses.append("(format_mode IS NULL OR format_mode='')")
    _append_date_conditions(clauses, params, query, "created_at")
    return (" WHERE " + " AND ".join(clauses) if clauses else ""), params


def _append_date_conditions(clauses: list[str], params: list[object], query: dict, column: str) -> None:
    start_date = str(query.get("start_date") or "")
    end_date = str(query.get("end_date") or "")
    if start_date:
        clauses.append(f"date({column})>=?")
        params.append(start_date)
    if end_date:
        clauses.append(f"date({column})<=?")
        params.append(end_date)
    if start_date or end_date:
        return
    date_range = str(query.get("date_range") or "")
    if date_range == "today":
        clauses.append(f"date({column})=date('now','localtime')")
    elif date_range == "7d":
        clauses.append(f"date({column})>=date('now','localtime','-6 days')")
    elif date_range == "30d":
        clauses.append(f"date({column})>=date('now','localtime','-29 days')")


def _ip_where(query: dict) -> tuple[str, list[object]]:
    clauses: list[str] = []
    params: list[object] = []
    search = str(query.get("ip_q") or "").strip()[:80]
    if search:
        clauses.append("t.ip LIKE ?")
        params.append(f"%{search}%")
    _append_date_conditions(clauses, params, query, "t.created_at")
    status = str(query.get("ip_status") or "")
    if status == "banned":
        clauses.append("EXISTS(SELECT 1 FROM banned_ips b WHERE b.ip=t.ip)")
    elif status == "normal":
        clauses.append("NOT EXISTS(SELECT 1 FROM banned_ips b WHERE b.ip=t.ip)")
    return (" WHERE " + " AND ".join(clauses) if clauses else ""), params


def _append_condition(clause: str, condition: str) -> str:
    """Append a fixed SQL condition to an optional existing WHERE clause."""
    return f"{clause} AND {condition}" if clause else f" WHERE {condition}"


def _count_error_tasks(conn, clause: str = "", params: list[object] | tuple[object, ...] = ()) -> int:
    """传入 SQLite 连接，返回监控中计为失败的任务数量。"""
    return conn.execute(
        f"SELECT COUNT(*) as c FROM tasks{_append_condition(clause, _ERROR_FILTER)}",
        [*params, *ERROR_STATUSES],
    ).fetchone()["c"]


def _load_daily_trend(conn) -> list:
    """传入 SQLite 连接，返回按日期聚合的任务趋势行列表。"""
    return conn.execute(
        f"""
        SELECT date(created_at) as date,
               COUNT(*) as total,
               SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) as done,
               SUM(CASE WHEN {_ERROR_FILTER} THEN 1 ELSE 0 END) as error
        FROM tasks
        GROUP BY date(created_at)
        ORDER BY date(created_at)
        """,
        ERROR_STATUSES,
    ).fetchall()


def _load_top_ips(
    conn,
    ip_size: int,
    ip_offset: int,
    clause: str,
    params: list[object],
    sort_column: str,
    order: str,
) -> list[dict]:
    """Return filtered IP aggregates using only a backend-selected sort expression."""
    activity_tiebreaker = f", last_rowid {order}" if sort_column == "last" else ""
    top_rows = conn.execute(
        f"""
        SELECT t.ip, COUNT(*) as c,
               SUM(CASE WHEN t.status='done' THEN 1 ELSE 0 END) as done,
               SUM(CASE WHEN t.{_ERROR_FILTER} THEN 1 ELSE 0 END) as error,
               MAX(t.created_at) as last,
               CASE WHEN EXISTS(SELECT 1 FROM banned_ips b WHERE b.ip=t.ip) THEN 1 ELSE 0 END AS banned,
               MAX(t.rowid) as last_rowid,
               (SELECT t2.filename FROM tasks t2 WHERE t2.ip=t.ip ORDER BY t2.rowid DESC LIMIT 1) AS last_filename
        FROM tasks t{clause}
        GROUP BY t.ip
        ORDER BY {sort_column} {order}{activity_tiebreaker}, t.ip ASC
        LIMIT ? OFFSET ?
        """,
        [*ERROR_STATUSES, *params, ip_size, ip_offset],
    ).fetchall()
    top_ips = []
    for row in top_rows:
        item = dict(row)
        item["banned"] = bool(item.get("banned"))
        top_ips.append(item)
    return top_ips


def _load_banned_ips(conn, query: dict) -> list[dict]:
    if str(query.get("ip_status") or "") == "normal":
        return []
    clauses: list[str] = []
    params: list[object] = []
    search = str(query.get("ip_q") or "").strip()[:80]
    if search:
        clauses.append("ip LIKE ?")
        params.append(f"%{search}%")
    start_date = str(query.get("start_date") or "")
    end_date = str(query.get("end_date") or "")
    if start_date:
        clauses.append("date(created_at)>=?")
        params.append(start_date)
    if end_date:
        clauses.append("date(created_at)<=?")
        params.append(end_date)
    if not start_date and not end_date:
        date_range = str(query.get("date_range") or "")
        if date_range == "today":
            clauses.append("date(created_at)=date('now','localtime')")
        elif date_range == "7d":
            clauses.append("date(created_at)>=date('now','localtime','-6 days')")
        elif date_range == "30d":
            clauses.append("date(created_at)>=date('now','localtime','-29 days')")
    clause = " WHERE " + " AND ".join(clauses) if clauses else ""
    return conn.execute(f"SELECT * FROM banned_ips{clause} ORDER BY created_at DESC, ip ASC", params).fetchall()


def _build_stats_payload(
    total,
    done,
    err,
    ips,
    filtered_ips,
    tbytes,
    avg_p,
    avg_ms,
    query,
    recent,
    recent_page,
    recent_size,
    recent_pages,
    days,
    top_ips,
    ip_page,
    ip_size,
    ip_pages,
    banned,
) -> dict:
    """传入统计原始值和分页结果，返回监控页/API 使用的最终字典。"""
    return {
        "total": total,
        "done": done,
        "error": err,
        "unique_ips": ips,
        "total_mb": round(tbytes / 1048576, 1),
        "avg_s": round(avg_ms / 1000, 2) if avg_ms else 0,
        "avg_paragraphs": round(avg_p, 1),
        "rate": round(done / total * 100, 1) if total else 0,
        "query": query,
        "recent": [dict(r) for r in recent],
        "recent_total": total,
        "recent_page": recent_page,
        "recent_size": recent_size,
        "recent_pages": recent_pages,
        "trend": [dict(d) for d in days],
        "top_ips": top_ips,
        "ip_total": filtered_ips,
        "ip_page": ip_page,
        "ip_size": ip_size,
        "ip_pages": ip_pages,
        "banned_ips": [dict(r) for r in banned],
    }
