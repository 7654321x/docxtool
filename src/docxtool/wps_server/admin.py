"""Administrator queries and status changes for the WPS plugin database."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import logging
from typing import Callable

from .config import WPS_OFFLINE_AFTER_SECONDS

LOGGER = logging.getLogger("docx_tool.wps")

DEFAULT_ADMIN_PAGE_SIZE = 20
MAX_ADMIN_PAGE_SIZE = 100
_USER_STATUSES = frozenset({"active", "disabled"})
_REQUEST_STATUSES = frozenset({"authorized", "success", "failed"})
_ONLINE_FILTERS = frozenset({"online", "offline"})
_ADMIN_ACTOR_TYPES = frozenset({"session", "legacy_token"})
WPS_USER_SORT_FIELDS = {
    "last_seen_at": "d.last_seen_at",
    "created_at": "d.created_at",
    "format_total": "format_total",
    "app_version": "d.app_version",
    "status": "identity_status",
}
WPS_TASK_SORT_FIELDS = {
    "requested_at": "r.requested_at",
    "document_name": "r.document_name",
    "command": "r.command",
    "status": "r.status",
    "duration_ms": "r.duration_ms",
    "paragraph_count": "r.paragraph_count",
    "app_version": "r.app_version",
}
WPS_COMMANDS = frozenset({"preview", "apply", "paper_preview", "paper_apply"})

_LEGACY_REQUEST_SELECT = """
    SELECT r.request_id,r.user_id,r.device_id,r.command,r.status,r.config_version,r.requested_at,
           r.finished_at,r.duration_ms,r.paragraph_count,r.document_name,r.app_version,
           r.error_code,u.username,COALESCE(d.machine_code,'') AS machine_code,
           COALESCE(d.device_name,'') AS device_name,COALESCE(d.platform,'') AS platform,'legacy' AS record_source
      FROM wps_format_requests r JOIN wps_users u ON u.id=r.user_id
      LEFT JOIN wps_devices d ON d.id=r.device_id
"""

_CURRENT_REQUEST_SELECT = """
    SELECT n.request_id,'' AS user_id,'' AS device_id,n.command,n.status,'' AS config_version,n.requested_at,
           n.finished_at,n.duration_ms,n.paragraph_count,n.document_name,n.app_version,
           n.error_code,'' AS username,n.machine_code,
           COALESCE(m.device_name,'') AS device_name,COALESCE(m.platform,'') AS platform,'current' AS record_source
      FROM wps_machine_format_requests n LEFT JOIN wps_machine_registry m ON m.machine_code=n.machine_code
"""

_LEGACY_FORMAT_REQUESTS = f"({_LEGACY_REQUEST_SELECT}) r"
_CURRENT_FORMAT_REQUESTS = f"({_CURRENT_REQUEST_SELECT}) r"
_ALL_FORMAT_REQUESTS = f"({_LEGACY_REQUEST_SELECT} UNION ALL {_CURRENT_REQUEST_SELECT}) r"


class WpsAdminError(RuntimeError):
    """Stable WPS administrator mutation failure with an HTTP-safe error code."""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        self.code = code
        self.message = message
        self.status = status
        super().__init__(code)


def _clean_text(value: object, *, limit: int = 80) -> str:
    """Return a bounded query value without changing its SQL parameter semantics."""
    return str(value or "").strip()[:limit]


def _valid_iso_date(value: object) -> bool:
    text = str(value or "").strip()
    if len(text) != 10:
        return False
    try:
        return date.fromisoformat(text).isoformat() == text
    except ValueError:
        return False


def _page_values(page: object, page_size: object) -> tuple[int, int, int]:
    """Normalize server-side pagination and return page, size, and offset."""
    try:
        normalized_page = max(1, int(page))
    except (TypeError, ValueError):
        normalized_page = 1
    try:
        normalized_size = int(page_size)
    except (TypeError, ValueError):
        normalized_size = DEFAULT_ADMIN_PAGE_SIZE
    normalized_size = max(1, min(MAX_ADMIN_PAGE_SIZE, normalized_size))
    return normalized_page, normalized_size, (normalized_page - 1) * normalized_size


def _page_result(rows, total: int, page: int, page_size: int) -> dict:
    """Return the canonical server-pagination response shape."""
    total = int(total)
    last_page = max(1, (total + page_size - 1) // page_size)
    page = min(page, last_page)
    return {
        "rows": [dict(row) for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def _page_for_total(total: int, requested_page: int, page_size: int) -> tuple[int, int]:
    """Clamp a requested page after counting and return the matching offset."""
    last_page = max(1, (int(total) + page_size - 1) // page_size)
    page = min(requested_page, last_page)
    return page, (page - 1) * page_size


def overview(*, connect_func: Callable, sql_lock, now: int) -> dict:
    with sql_lock:
        conn = connect_func()
        try:
            row = conn.execute(
                f"""SELECT
                     (SELECT COUNT(*) FROM wps_machine_registry) AS users,
                     (SELECT COUNT(*) FROM wps_machine_registry m WHERE m.last_seen_at>=?) AS online_devices,
                     (SELECT COUNT(*) FROM {_CURRENT_FORMAT_REQUESTS}) AS requests,
                     (SELECT COUNT(*) FROM wps_format_requests WHERE status='authorized') AS historical_pending,
                     (SELECT COUNT(*) FROM {_CURRENT_FORMAT_REQUESTS} WHERE status='success') AS success,
                     (SELECT COUNT(*) FROM {_CURRENT_FORMAT_REQUESTS} WHERE status='failed') AS failed,
                     (SELECT COALESCE(AVG(duration_ms), 0) FROM {_CURRENT_FORMAT_REQUESTS} WHERE status IN ('success','failed')) AS average_duration_ms,
                     (SELECT COUNT(*) FROM {_CURRENT_FORMAT_REQUESTS} WHERE date(requested_at,'unixepoch','localtime')=date(?,'unixepoch','localtime')) AS today_requests,
                     (SELECT COUNT(*) FROM {_CURRENT_FORMAT_REQUESTS} WHERE date(requested_at,'unixepoch','localtime')=date(?,'unixepoch','localtime') AND status='success') AS today_success,
                     (SELECT COUNT(*) FROM {_CURRENT_FORMAT_REQUESTS} WHERE date(requested_at,'unixepoch','localtime')=date(?,'unixepoch','localtime') AND status='failed') AS today_failed""",
                (now - WPS_OFFLINE_AFTER_SECONDS, now, now, now),
            ).fetchone()
        finally:
            conn.close()
    return dict(row)


def list_users(
    *,
    connect_func: Callable,
    sql_lock,
    now: int,
    query: str = "",
    status: str = "",
    online: str = "",
    version: str = "",
    region: str = "",
    first_seen_range: str = "",
    date_range: str = "",
    start_date: str = "",
    end_date: str = "",
    sort: str = "last_seen_at",
    order: str = "desc",
    page: int = 1,
    page_size: int = DEFAULT_ADMIN_PAGE_SIZE,
) -> dict:
    """Return one row per persisted machine identity with filtered WPS activity."""
    where: list[str] = ["(d.machine_code <> '' OR EXISTS(SELECT 1 FROM wps_device_credentials c WHERE c.device_id=d.id))"]
    params: list[object] = []
    search = _clean_text(query).lower()
    normalized_status = _clean_text(status, limit=20)
    normalized_online = _clean_text(online, limit=20)
    normalized_version = _clean_text(version, limit=40)
    normalized_region = _clean_text(region, limit=80)
    normalized_first_seen = _clean_text(date_range or first_seen_range, limit=20)
    threshold = int(now) - WPS_OFFLINE_AFTER_SECONDS
    if search:
        where.append("(d.machine_code LIKE ? OR EXISTS(SELECT 1 FROM wps_device_credentials c WHERE c.device_id=d.id AND c.machine_code LIKE ?))")
        params.extend((f"%{search}%", f"%{search}%"))
    if normalized_status == "disabled":
        where.append("(d.status='disabled' OR u.status='disabled')")
    elif normalized_status == "online":
        where.append("d.status='active' AND u.status='active' AND d.last_seen_at>=?")
        params.append(threshold)
    elif normalized_status == "offline":
        where.append("d.status='active' AND u.status='active' AND d.last_seen_at<?")
        params.append(threshold)
    elif normalized_status == "active":
        where.append("d.status='active' AND u.status='active'")
    elif normalized_online == "online":
        where.append("d.status='active' AND u.status='active' AND d.last_seen_at>=?")
        params.append(threshold)
    elif normalized_online == "offline":
        where.append("d.status='active' AND u.status='active' AND d.last_seen_at<?")
        params.append(threshold)
    if normalized_version:
        where.append("d.app_version LIKE ?")
        params.append(f"%{normalized_version}%")
    if normalized_region:
        pattern = f"%{normalized_region}%"
        where.append("(d.last_ip_country LIKE ? OR d.last_ip_region LIKE ? OR d.last_ip_city LIKE ?)")
        params.extend((pattern, pattern, pattern))
    if start_date and _valid_iso_date(start_date):
        where.append("date(d.created_at,'unixepoch','localtime')>=?")
        params.append(start_date)
    if end_date and _valid_iso_date(end_date):
        where.append("date(d.created_at,'unixepoch','localtime')<=?")
        params.append(end_date)
    if not start_date and not end_date:
        if normalized_first_seen == "today":
            where.append("date(d.created_at,'unixepoch','localtime')=date('now','localtime')")
        elif normalized_first_seen == "7d":
            where.append("date(d.created_at,'unixepoch','localtime')>=date('now','localtime','-6 days')")
        elif normalized_first_seen == "30d":
            where.append("date(d.created_at,'unixepoch','localtime')>=date('now','localtime','-29 days')")
    clause = " WHERE " + " AND ".join(where)
    order = "ASC" if str(order).lower() == "asc" else "DESC"
    sort_expression = WPS_USER_SORT_FIELDS.get(str(sort), WPS_USER_SORT_FIELDS["last_seen_at"])
    requested_page, normalized_size, _ = _page_values(page, page_size)
    with sql_lock:
        conn = connect_func()
        try:
            source = "wps_devices d JOIN wps_users u ON u.id=d.user_id"
            total = conn.execute(f"SELECT COUNT(*) FROM {source}{clause}", params).fetchone()[0]
            requested_page, offset = _page_for_total(total, requested_page, normalized_size)
            rows = conn.execute(
                f"""SELECT u.id,u.status AS user_status,u.created_at AS user_created_at,
                       d.id AS device_id,COALESCE(NULLIF(d.machine_code,''),(SELECT c.machine_code FROM wps_device_credentials c WHERE c.device_id=d.id ORDER BY created_at LIMIT 1),'') AS machine_code,d.device_name,d.platform,d.app_version,
                       d.status AS device_status,d.created_at AS device_created_at,d.last_seen_at,
                       d.last_ip,d.last_ip_country,d.last_ip_region,d.last_ip_city,
                       CASE WHEN u.status='disabled' OR d.status='disabled' THEN 'disabled'
                            WHEN d.status='active' AND d.last_seen_at>=? THEN 'online'
                            ELSE 'offline' END AS identity_status,
                       CASE WHEN u.status='active' AND d.status='active' AND d.last_seen_at>=? THEN 1 ELSE 0 END AS online,
                       (SELECT COUNT(*) FROM wps_format_requests r WHERE r.device_id=d.id) AS format_total,
                       (SELECT COUNT(*) FROM wps_format_requests r WHERE r.device_id=d.id AND r.status='success') AS format_success,
                       (SELECT COUNT(*) FROM wps_format_requests r WHERE r.device_id=d.id AND r.status='failed') AS format_failed,
                       (SELECT COUNT(*) FROM wps_format_requests r WHERE r.device_id=d.id AND r.status='authorized') AS format_pending
                   FROM {source}{clause}
                   ORDER BY {sort_expression} {order}, d.id DESC
                   LIMIT ? OFFSET ?""",
                [threshold, threshold, *params, normalized_size, offset],
            ).fetchall()
        finally:
            conn.close()
    return _page_result(rows, total, requested_page, normalized_size)


def list_machine_registry(
    *, connect_func: Callable, sql_lock,
    query: str = "", version: str = "", page: int = 1,
    page_size: int = DEFAULT_ADMIN_PAGE_SIZE,
) -> dict:
    """Read-only device labels; no account details, authorization or owner lookup."""
    clauses = []
    params = []
    search = _clean_text(query, limit=80)
    if search:
        clauses.append("(machine_code LIKE ? OR device_name LIKE ?)")
        params.extend([f"%{search}%", f"%{search}%"])
    current_version = _clean_text(version, limit=40)
    if current_version:
        clauses.append("app_version LIKE ?")
        params.append(f"%{current_version}%")
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    requested_page, size, _ = _page_values(page, page_size)
    with sql_lock:
        conn = connect_func()
        try:
            total = conn.execute(
                "SELECT COUNT(*) FROM wps_machine_registry" + where, params,
            ).fetchone()[0]
            selected_page, offset = _page_for_total(total, requested_page, size)
            rows = conn.execute(
                """SELECT machine_code,device_name,platform,app_version,
                          first_seen_at,last_seen_at,seen_count
                   FROM wps_machine_registry""" + where +
                " ORDER BY last_seen_at DESC,machine_code LIMIT ? OFFSET ?",
                [*params, size, offset],
            ).fetchall()
        finally:
            conn.close()
    return _page_result(rows, total, selected_page, size)


def list_devices(
    *,
    connect_func: Callable,
    sql_lock,
    now: int,
    query: str = "",
    status: str = "",
    online: str = "",
    version: str = "",
    user_id: str = "",
    page: int = 1,
    page_size: int = DEFAULT_ADMIN_PAGE_SIZE,
) -> dict:
    """Return a server-paged WPS device list with scoped filters."""
    where: list[str] = []
    params: list[object] = []
    search = _clean_text(query).lower()
    normalized_status = _clean_text(status, limit=20)
    normalized_online = _clean_text(online, limit=20)
    normalized_version = _clean_text(version, limit=40)
    normalized_user_id = _clean_text(user_id, limit=120)
    threshold = int(now) - WPS_OFFLINE_AFTER_SECONDS
    if search:
        where.append(
            "(u.username_norm LIKE ? OR d.machine_code LIKE ? OR "
            "d.device_name LIKE ? OR d.id LIKE ? OR d.last_ip LIKE ? OR "
            "EXISTS(SELECT 1 FROM wps_device_credentials c WHERE c.device_id=d.id AND c.machine_code LIKE ?))"
        )
        pattern = f"%{search}%"
        params.extend((pattern, pattern, pattern, pattern, pattern, pattern))
    if normalized_status in _USER_STATUSES:
        where.append("d.status=?")
        params.append(normalized_status)
    if normalized_online == "online":
        where.append("d.status='active' AND d.last_seen_at>=?")
        params.append(threshold)
    elif normalized_online == "offline":
        where.append("NOT (d.status='active' AND d.last_seen_at>=?)")
        params.append(threshold)
    if normalized_version:
        where.append("d.app_version LIKE ?")
        params.append(f"%{normalized_version}%")
    if normalized_user_id:
        where.append("d.user_id=?")
        params.append(normalized_user_id)
    clause = " WHERE " + " AND ".join(where) if where else ""
    requested_page, normalized_size, _ = _page_values(page, page_size)
    with sql_lock:
        conn = connect_func()
        try:
            total = conn.execute(
                f"SELECT COUNT(*) FROM wps_devices d JOIN wps_users u ON u.id=d.user_id{clause}",
                params,
            ).fetchone()[0]
            requested_page, offset = _page_for_total(total, requested_page, normalized_size)
            rows = conn.execute(
                f"""SELECT d.*, u.username,
                       (SELECT c.machine_code FROM wps_device_credentials c WHERE c.device_id=d.id ORDER BY c.created_at LIMIT 1) AS _credential_machine_code,
                       CASE WHEN d.status='active' AND d.last_seen_at>=? THEN 1 ELSE 0 END AS online,
                       (SELECT COUNT(*) FROM wps_format_requests r WHERE r.device_id=d.id) AS format_total
                   FROM wps_devices d JOIN wps_users u ON u.id=d.user_id{clause}
                   ORDER BY d.last_seen_at DESC, d.created_at DESC, d.id DESC
                   LIMIT ? OFFSET ?""",
                [threshold, *params, normalized_size, offset],
            ).fetchall()
        finally:
            conn.close()
    page_data = _page_result(rows, total, requested_page, normalized_size)
    for item in page_data["rows"]:
        bound_machine = item.pop("_credential_machine_code", "")
        if not item.get("machine_code"):
            item["machine_code"] = bound_machine or ""
    return page_data


def list_format_requests(
    *,
    connect_func: Callable,
    sql_lock,
    query: str = "",
    status: str = "",
    command: str = "",
    version: str = "",
    user_id: str = "",
    device_id: str = "",
    source: str = "",
    duration_only: bool = False,
    date_range: str = "",
    start_date: str = "",
    end_date: str = "",
    sort: str = "requested_at",
    order: str = "desc",
    now: int | None = None,
    page: int = 1,
    page_size: int = DEFAULT_ADMIN_PAGE_SIZE,
) -> dict:
    """Return a filtered WPS request list with allowlisted stable sorting."""
    where: list[str] = []
    params: list[object] = []
    search = _clean_text(query).lower()
    normalized_status = _clean_text(status, limit=20)
    normalized_command = _clean_text(command, limit=32)
    normalized_version = _clean_text(version, limit=40)
    normalized_user_id = _clean_text(user_id, limit=120)
    normalized_device_id = _clean_text(device_id, limit=120)
    normalized_source = _clean_text(source, limit=20)
    if search:
        where.append("(r.request_id LIKE ? OR COALESCE(r.document_name,'') LIKE ? OR COALESCE(r.machine_code, '') LIKE ?)")
        pattern = f"%{search}%"
        params.extend((pattern, pattern, pattern))
    if normalized_status in _REQUEST_STATUSES:
        where.append("r.status=?")
        params.append(normalized_status)
    if normalized_command in WPS_COMMANDS:
        where.append("r.command=?")
        params.append(normalized_command)
    if normalized_version:
        where.append("r.app_version LIKE ?")
        params.append(f"%{normalized_version}%")
    if normalized_user_id:
        where.append("r.user_id=?")
        params.append(normalized_user_id)
    if normalized_device_id:
        where.append("r.device_id=?")
        params.append(normalized_device_id)
    if duration_only:
        where.append("r.duration_ms>0")
    if _valid_iso_date(start_date):
        where.append("date(r.requested_at,'unixepoch','localtime')>=?")
        params.append(str(start_date))
    if _valid_iso_date(end_date):
        where.append("date(r.requested_at,'unixepoch','localtime')<=?")
        params.append(str(end_date))
    if not _valid_iso_date(start_date) and not _valid_iso_date(end_date) and str(date_range) in {"today", "7d", "30d"}:
        today = datetime.fromtimestamp(int(now if now is not None else datetime.now().timestamp())).date()
        days = {"today": 1, "7d": 7, "30d": 30}[str(date_range)]
        start = (today - timedelta(days=days - 1)).isoformat()
        where.append("date(r.requested_at,'unixepoch','localtime')>=?")
        params.append(start)
    clause = " WHERE " + " AND ".join(where) if where else ""
    order_sql = "ASC" if str(order).lower() == "asc" else "DESC"
    sort_expression = WPS_TASK_SORT_FIELDS.get(str(sort), WPS_TASK_SORT_FIELDS["requested_at"])
    requested_page, normalized_size, _ = _page_values(page, page_size)
    source_query = {
        "current": _CURRENT_FORMAT_REQUESTS,
        "legacy": _LEGACY_FORMAT_REQUESTS,
    }.get(normalized_source, _ALL_FORMAT_REQUESTS)
    with sql_lock:
        conn = connect_func()
        try:
            total = conn.execute(f"SELECT COUNT(*) FROM {source_query}{clause}", params).fetchone()[0]
            requested_page, offset = _page_for_total(total, requested_page, normalized_size)
            rows = conn.execute(
                f"""SELECT r.* FROM {source_query}{clause}
                   ORDER BY {sort_expression} {order_sql}, r.request_id DESC
                   LIMIT ? OFFSET ?""",
                [*params, normalized_size, offset],
            ).fetchall()
        finally:
            conn.close()
    return _page_result(rows, total, requested_page, normalized_size)


def format_request_detail(request_id: str, *, connect_func: Callable, sql_lock) -> dict:
    """Return one exact WPS request with its safe filename and machine identity."""
    normalized_id = _clean_text(request_id, limit=160)
    if not normalized_id:
        return {}
    source = _ALL_FORMAT_REQUESTS
    with sql_lock:
        conn = connect_func()
        try:
            row = conn.execute(
                f"""SELECT r.*, r.user_id AS account_id FROM {source} WHERE r.request_id=?""",
                (normalized_id,),
            ).fetchone()
        finally:
            conn.close()
    return dict(row) if row is not None else {}


def overview_trend(*, connect_func: Callable, sql_lock, now: int, days: int = 7) -> list[dict]:
    """Return one local-calendar-day trend row for current machine-code tasks only."""
    normalized_days = max(1, min(31, int(days)))
    last_day = datetime.fromtimestamp(int(now)).date()
    first_day = last_day - timedelta(days=normalized_days - 1)
    cutoff = max(0, int(now) - normalized_days * 86_400)
    with sql_lock:
        conn = connect_func()
        try:
            rows = conn.execute(
                f"""SELECT strftime('%Y-%m-%d', requested_at, 'unixepoch', 'localtime') AS date,
                           COUNT(*) AS total,
                           SUM(CASE WHEN status='success' THEN 1 ELSE 0 END) AS success,
                           SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed
                    FROM {_CURRENT_FORMAT_REQUESTS}
                    WHERE requested_at>=?
                    GROUP BY strftime('%Y-%m-%d', requested_at, 'unixepoch', 'localtime')
                    ORDER BY date ASC""",
                (cutoff,),
            ).fetchall()
        finally:
            conn.close()
    recorded = {str(row["date"]): dict(row) for row in rows}
    result = []
    for offset in range(normalized_days):
        current = first_day + timedelta(days=offset)
        key = current.isoformat()
        result.append(recorded.get(key, {"date": key, "total": 0, "success": 0, "failed": 0}))
    return result


def user_detail(user_id: str, *, connect_func: Callable, sql_lock, now: int, device_id: str = "") -> dict:
    """Return user identity and summary fields; list tabs are paged separately."""
    threshold = int(now) - WPS_OFFLINE_AFTER_SECONDS
    with sql_lock:
        conn = connect_func()
        try:
            user = conn.execute("SELECT * FROM wps_users WHERE id=?", (user_id,)).fetchone()
            if user is None:
                return {}
            summary = conn.execute(
                """SELECT
                       (SELECT COUNT(*) FROM wps_devices d WHERE d.user_id=?) AS device_count,
                       (SELECT COUNT(*) FROM wps_devices d WHERE d.user_id=? AND d.status='active' AND d.last_seen_at>=?) AS online_devices,
                       (SELECT COUNT(*) FROM wps_format_requests r WHERE r.user_id=?) AS format_total,
                       (SELECT COUNT(*) FROM wps_format_requests r WHERE r.user_id=? AND r.status='success') AS format_success,
                       (SELECT COUNT(*) FROM wps_format_requests r WHERE r.user_id=? AND r.status='failed') AS format_failed,
                       (SELECT COUNT(*) FROM wps_format_requests r WHERE r.user_id=? AND r.status='authorized') AS format_pending,
                       (SELECT COALESCE(AVG(r.duration_ms), 0) FROM wps_format_requests r
                        WHERE r.user_id=? AND r.status IN ('success','failed')) AS average_duration_ms""",
                (user_id, user_id, threshold, user_id, user_id, user_id, user_id, user_id),
            ).fetchone()
            normalized_device_id = _clean_text(device_id, limit=120)
            current_device = conn.execute(
                """SELECT d.id,COALESCE(NULLIF(d.machine_code,''),(SELECT c.machine_code FROM wps_device_credentials c WHERE c.device_id=d.id ORDER BY c.created_at LIMIT 1),'') AS machine_code,d.device_name,d.platform,d.app_version,d.status,
                           d.last_seen_at,d.created_at,d.last_ip,d.last_ip_country,
                           d.last_ip_region,d.last_ip_city,
                           CASE WHEN d.status='active' AND d.last_seen_at>=? THEN 1 ELSE 0 END AS online
                   FROM wps_devices d
                   WHERE d.user_id=? AND (?='' OR d.id=?)
                   ORDER BY CASE WHEN ?<>'' THEN 0 ELSE 1 END,
                            CASE WHEN d.status='active' AND d.last_seen_at>=? THEN 1 ELSE 0 END DESC,
                            d.last_seen_at DESC,d.created_at DESC,d.id DESC
                   LIMIT 1""",
                (threshold, user_id, normalized_device_id, normalized_device_id, normalized_device_id, threshold),
            ).fetchone()
        finally:
            conn.close()
    return {
        "user": dict(user),
        "summary": dict(summary),
        "current_device": dict(current_device) if current_device is not None else None,
    }


def list_admin_audit_logs(
    user_id: str,
    *,
    connect_func: Callable,
    sql_lock,
    page: int = 1,
    page_size: int = DEFAULT_ADMIN_PAGE_SIZE,
) -> dict:
    """Return server-paged, non-sensitive WPS administrator audit facts for one user."""
    requested_page, normalized_size, _ = _page_values(page, page_size)
    with sql_lock:
        conn = connect_func()
        try:
            total = int(
                conn.execute(
                    "SELECT COUNT(*) FROM wps_admin_audit_logs WHERE target_user_id=?",
                    (user_id,),
                ).fetchone()[0]
            )
            requested_page, offset = _page_for_total(total, requested_page, normalized_size)
            rows = conn.execute(
                """SELECT audit_id,actor_type,actor_session_id_short,target_user_id,event,result,error_code,correlation_id,created_at
                   FROM wps_admin_audit_logs WHERE target_user_id=?
                   ORDER BY created_at DESC, audit_id DESC LIMIT ? OFFSET ?""",
                (user_id, normalized_size, offset),
            ).fetchall()
        finally:
            conn.close()
    return _page_result(rows, total, requested_page, normalized_size)
