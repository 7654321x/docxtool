"""Best-effort public IP geolocation lookup and persistent task cache.

The lookup sends only a validated public IP address to the IPWho.is HTTPS API.
It is deliberately asynchronous when scheduled so enrichment never blocks upload
or document processing.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import logging
import queue
import threading
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from docxtool.document.diagnostics.logging import log_event


_LOGGER = logging.getLogger("docx_tool.web.ip_geolocation")

API_BASE_URL = "https://ipwho.is/"
REQUEST_TIMEOUT_SECONDS = 3
MAX_RESPONSE_BYTES = 65536
CACHE_TTL_SECONDS = 30 * 24 * 60 * 60
FAILURE_RETRY_SECONDS = 15 * 60
RATE_LIMIT_RETRY_SECONDS = 24 * 60 * 60


class IPGeolocationError(RuntimeError):
    """Provider response error with an optional retry delay."""

    def __init__(
        self,
        message: str,
        retry_after_seconds: int = FAILURE_RETRY_SECONDS,
        rate_limited: bool = False,
    ):
        super().__init__(message)
        self.retry_after_seconds = max(60, int(retry_after_seconds))
        self.rate_limited = bool(rate_limited)


def normalize_public_ip(value: object) -> str:
    """Return a canonical public IPv4/IPv6 address, or an empty string."""
    try:
        address = ipaddress.ip_address(str(value or "").strip())
    except ValueError:
        return ""
    return str(address) if address.is_global else ""


def _retry_after_seconds(headers, default: int) -> int:
    value = headers.get("Retry-After") if headers is not None else None
    try:
        return max(60, int(value))
    except (TypeError, ValueError):
        return default


def _clean_location_part(value: object) -> str:
    return str(value or "").strip()[:80]


def lookup_ip_location(ip: str, *, opener=None, timeout: int = REQUEST_TIMEOUT_SECONDS) -> dict[str, str]:
    """Query IPWho.is over HTTPS and return normalized country/region/city data."""
    normalized_ip = normalize_public_ip(ip)
    if not normalized_ip:
        raise ValueError("仅支持公网 IPv4 或 IPv6 地址")

    query = urlencode({
        "lang": "zh-CN",
        "fields": "success,message,country,region,city",
    })
    url = API_BASE_URL + quote(normalized_ip, safe=":") + "?" + query
    request = Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "OneClickFormat-IP-Geolocation/1.0",
        },
    )
    open_request = opener or urlopen

    try:
        response = open_request(request, timeout=timeout)
    except HTTPError as error:
        default_retry = RATE_LIMIT_RETRY_SECONDS if error.code == 429 else FAILURE_RETRY_SECONDS
        retry_after = _retry_after_seconds(error.headers, default_retry)
        raise IPGeolocationError(
            "IP 归属地服务返回 HTTP {}".format(error.code),
            retry_after_seconds=retry_after,
            rate_limited=error.code == 429,
        ) from error

    with response:
        status = int(getattr(response, "status", 200) or 200)
        if status != 200:
            raise IPGeolocationError("IP 归属地服务返回 HTTP {}".format(status))
        body = response.read(MAX_RESPONSE_BYTES + 1)

    if len(body) > MAX_RESPONSE_BYTES:
        raise IPGeolocationError("IP 归属地服务响应超过允许大小")

    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise IPGeolocationError("IP 归属地服务返回无效 JSON") from error

    if not isinstance(payload, dict) or payload.get("success") is not True:
        message = _clean_location_part(payload.get("message") if isinstance(payload, dict) else "")
        raise IPGeolocationError(message or "IP 归属地查询未成功")

    country = _clean_location_part(payload.get("country"))
    region = _clean_location_part(payload.get("region"))
    city = _clean_location_part(payload.get("city"))
    parts = []
    for part in (country, region, city):
        if part and part not in parts:
            parts.append(part)

    return {
        "ip": normalized_ip,
        "country": country,
        "region": region,
        "city": city,
        "location": " · ".join(parts),
    }


class IPGeolocationWorker:
    """Single background worker with persistent success cache and retry cooldown."""

    def __init__(
        self,
        *,
        connect,
        sql_lock,
        lookup=lookup_ip_location,
        now_func=time.time,
        queue_size: int = 1000,
        logger=None,
    ):
        self._connect = connect
        self._sql_lock = sql_lock
        self._lookup = lookup
        self._now_func = now_func
        self._queue = queue.Queue(maxsize=queue_size)
        self._pending = set()
        self._pending_lock = threading.Lock()
        self._thread = None
        self._provider_retry_after = 0
        self._logger = logger or logging.getLogger(__name__)

    def schedule(self, ip: str) -> bool:
        """Queue one public IP lookup without performing network I/O in the caller."""
        raw_ip = str(ip or "").strip()
        normalized_ip = normalize_public_ip(raw_ip)
        if not normalized_ip:
            return False

        with self._pending_lock:
            if raw_ip in self._pending:
                return False
            try:
                self._queue.put_nowait(raw_ip)
            except queue.Full as exc:
                log_event(
                    self._logger,
                    logging.WARNING,
                    "web.ip_geolocation.queue.full",
                    "IP 归属地查询队列已满，本次查询未排队",
                    module="web",
                    component="ip_geolocation",
                    fields={"stage": "lookup_enqueue"},
                    error=exc,
                )
                return False
            self._pending.add(raw_ip)
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run,
                    name="docxtool-ip-geolocation",
                    daemon=True,
                )
                self._thread.start()
        return True

    def process_ip(self, ip: str) -> bool:
        """Resolve one IP synchronously; exposed for deterministic tests and CLI jobs."""
        raw_ip = str(ip or "").strip()
        normalized_ip = normalize_public_ip(raw_ip)
        if not normalized_ip:
            return False

        now = int(self._now_func())
        cached = None
        with self._sql_lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT location,fetched_at,retry_after FROM ip_geolocation_cache WHERE ip=?",
                    (normalized_ip,),
                ).fetchone()
                cached = dict(row) if row is not None else None
                if cached:
                    fetched_at = int(cached.get("fetched_at") or 0)
                    retry_after = int(cached.get("retry_after") or 0)
                    is_fresh = fetched_at > 0 and now - fetched_at < CACHE_TTL_SECONDS
                    if is_fresh or retry_after > now:
                        location = str(cached.get("location") or "")
                        if location:
                            self._update_task_location(conn, raw_ip, location)
                        conn.commit()
                        return bool(location)
            finally:
                conn.close()

        if self._provider_retry_after > now:
            return False

        try:
            result = self._lookup(normalized_ip)
        except Exception as error:
            retry_seconds = int(
                getattr(error, "retry_after_seconds", FAILURE_RETRY_SECONDS)
                or FAILURE_RETRY_SECONDS
            )
            retry_at = now + max(60, retry_seconds)
            if getattr(error, "rate_limited", False):
                self._provider_retry_after = max(self._provider_retry_after, retry_at)
            with self._sql_lock:
                conn = self._connect()
                try:
                    conn.execute(
                        """INSERT INTO ip_geolocation_cache(ip,location,fetched_at,retry_after)
                           VALUES(?,?,0,?)
                           ON CONFLICT(ip) DO UPDATE SET retry_after=excluded.retry_after""",
                        (normalized_ip, "", retry_at),
                    )
                    if cached and cached.get("location"):
                        self._update_task_location(conn, raw_ip, str(cached["location"]))
                    conn.commit()
                finally:
                    conn.close()
            log_event(
                self._logger,
                logging.WARNING,
                "web.ip_geolocation.lookup.failed",
                "IP 归属地查询失败，排版任务不受影响，稍后重试",
                module="web",
                component="ip_geolocation",
                fields={"error_type": type(error).__name__},
            )
            return False

        location = str(result.get("location") or "")[:260]
        with self._sql_lock:
            conn = self._connect()
            try:
                conn.execute(
                    """INSERT INTO ip_geolocation_cache(ip,location,fetched_at,retry_after)
                       VALUES(?,?,?,0)
                       ON CONFLICT(ip) DO UPDATE SET
                       location=excluded.location,
                       fetched_at=excluded.fetched_at,
                       retry_after=0""",
                    (normalized_ip, location, now),
                )
                if location:
                    self._update_task_location(conn, raw_ip, location)
                conn.commit()
            finally:
                conn.close()
        return bool(location)

    @staticmethod
    def _update_task_location(conn, raw_ip: str, location: str) -> None:
        conn.execute(
            """UPDATE tasks SET ip_location=?
               WHERE COALESCE(NULLIF(client_ip,''),ip,'')=?""",
            (location, raw_ip),
        )

    def _run(self) -> None:
        while True:
            raw_ip = self._queue.get()
            try:
                self.process_ip(raw_ip)
            except Exception as error:
                log_event(
                    self._logger,
                    logging.ERROR,
                    "web.ip_geolocation.worker.failed",
                    "IP 归属地后台任务写入失败，Web 排版任务保持正常",
                    module="web",
                    component="ip_geolocation",
                    fields={"error_type": type(error).__name__},
                )
            finally:
                with self._pending_lock:
                    self._pending.discard(raw_ip)
                self._queue.task_done()


def main(argv=None) -> int:
    """Run a one-off IP lookup: python -m docxtool.web.ip_geolocation 8.8.8.8."""
    parser = argparse.ArgumentParser(description="查询公网 IP 归属地")
    parser.add_argument("ip", help="公网 IPv4 或 IPv6 地址")
    args = parser.parse_args(argv)
    try:
        result = lookup_ip_location(args.ip)
    except Exception as error:
        log_event(
            _LOGGER,
            logging.ERROR,
            "web.ip_geolocation.cli.failed",
            "IP 归属地查询失败",
            module="web",
            component="ip_geolocation",
            fields={"stage": "manual_lookup", "error_type": type(error).__name__},
            error=error,
        )
        print(
            json.dumps(
                {"success": False, "message": "IP 归属地查询失败", "error_type": type(error).__name__},
                ensure_ascii=False,
            )
        )
        return 1
    print(json.dumps({"success": True, **result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
