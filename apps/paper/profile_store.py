"""Account-scoped paper formatting profiles.

The paper domain owns this store so WPS only adapts the local Control API.  A
profile is a validated copy of a built-in paper template; recognition patterns,
flow order, pagination and section rules are deliberately not editable by the
settings page.
"""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
from typing import Iterator

from .engine.config_loader import load_template_config_from_mapping
from .errors import PaperTemplateError
from .templates import list_templates, template_mapping


MAX_PROFILE_NAME_CHARS = 80
MAX_PROFILE_CONFIG_BYTES = 256 * 1024
DEFAULT_SYSTEM_TEMPLATE_ID = "xizheng"


class PaperProfileError(PaperTemplateError):
    """Stable local profile storage or optimistic-concurrency failure."""


def paper_profile_database_path() -> Path:
    root = os.environ.get("LOCALAPPDATA")
    if not root:
        raise PaperProfileError("PAPER_PROFILE_DATABASE_FAILED")
    return Path(root) / "DocxTool" / "paper" / "paper_profiles.db"


def _owner_id(value: str) -> str:
    owner = str(value or "").strip()
    if not owner:
        raise PaperProfileError("PAPER_PROFILE_ACCOUNT_REQUIRED")
    return owner


def _profile_name(value: str) -> tuple[str, str]:
    name = re.sub(r"\s+", " ", str(value or "")).strip()
    if not name:
        raise PaperProfileError("PAPER_PROFILE_NAME_REQUIRED")
    if len(name) > MAX_PROFILE_NAME_CHARS:
        raise PaperProfileError("PAPER_PROFILE_NAME_TOO_LONG")
    return name, name.casefold()


def _template_id(config: dict) -> str:
    value = config.get("template_id")
    if not isinstance(value, str) or not value.strip():
        raise PaperProfileError("PAPER_PROFILE_TEMPLATE_REQUIRED")
    return value.strip()


def _validated_config(config: object) -> tuple[str, str]:
    if not isinstance(config, dict):
        raise PaperProfileError("PAPER_PROFILE_CONFIG_INVALID")
    template_id = _template_id(config)
    try:
        # This also verifies that the template id remains one of the shipped
        # templates without allowing arbitrary paths or user code.
        template_mapping(template_id)
        parsed = load_template_config_from_mapping(
            config, source_path="<paper-profile>"
        )
    except PaperTemplateError as exc:
        raise PaperProfileError("PAPER_PROFILE_CONFIG_INVALID") from exc
    payload = json.dumps(config, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    if len(payload.encode("utf-8")) > MAX_PROFILE_CONFIG_BYTES:
        raise PaperProfileError("PAPER_PROFILE_CONFIG_INVALID")
    return payload, parsed.version


class PaperProfileStore:
    def __init__(self, database_path: Path | None = None, *, now_func=time.time) -> None:
        self.database_path = (
            Path(database_path) if database_path else paper_profile_database_path()
        )
        self._now = now_func
        self._lock = threading.RLock()

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn = None
        try:
            self.database_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.database_path))
            conn.row_factory = sqlite3.Row
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS paper_profiles (
                    profile_id TEXT PRIMARY KEY,
                    owner_user_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    name_key TEXT NOT NULL,
                    template_id TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    UNIQUE(owner_user_id, name_key)
                );
                CREATE INDEX IF NOT EXISTS idx_paper_profiles_owner_updated
                    ON paper_profiles(owner_user_id, updated_at DESC);
                CREATE TABLE IF NOT EXISTS paper_profile_state (
                    owner_user_id TEXT PRIMARY KEY,
                    active_profile_id TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                """
            )
            yield conn
        except PaperProfileError:
            raise
        except (OSError, sqlite3.Error) as exc:
            raise PaperProfileError("PAPER_PROFILE_DATABASE_FAILED") from exc
        finally:
            if conn is not None:
                conn.close()

    def _now_int(self) -> int:
        return int(self._now())

    @staticmethod
    def _system_profile(template_id: str) -> dict:
        config = template_mapping(template_id)
        return {
            "profile_id": f"system:{template_id}",
            "name": str(config.get("name", template_id)),
            "is_system": True,
            "template_id": template_id,
            "version": str(config.get("version", "")),
            "revision": 0,
            "format_config": config,
        }

    def _ensure_state(self, conn: sqlite3.Connection, owner: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM paper_profile_state WHERE owner_user_id=?", (owner,)
        ).fetchone()
        if row is not None:
            return row
        now = self._now_int()
        conn.execute(
            "INSERT INTO paper_profile_state(owner_user_id, active_profile_id, updated_at) VALUES (?, ?, ?)",
            (owner, f"system:{DEFAULT_SYSTEM_TEMPLATE_ID}", now),
        )
        return conn.execute(
            "SELECT * FROM paper_profile_state WHERE owner_user_id=?", (owner,)
        ).fetchone()

    @staticmethod
    def _row_config(row: sqlite3.Row) -> dict:
        try:
            config = json.loads(row["config_json"])
        except (TypeError, json.JSONDecodeError) as exc:
            raise PaperProfileError("PAPER_PROFILE_DATABASE_FAILED") from exc
        try:
            load_template_config_from_mapping(config, source_path="<paper-profile>")
        except PaperTemplateError as exc:
            raise PaperProfileError("PAPER_PROFILE_DATABASE_FAILED") from exc
        return config

    def _custom_profile(self, row: sqlite3.Row, *, include_config: bool) -> dict:
        result = {
            "profile_id": row["profile_id"],
            "name": row["name"],
            "is_system": False,
            "template_id": row["template_id"],
            "version": str(self._row_config(row).get("version", "")),
            "revision": int(row["revision"]),
        }
        if include_config:
            result["format_config"] = self._row_config(row)
        return result

    @staticmethod
    def _owned_row(conn: sqlite3.Connection, owner: str, profile_id: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM paper_profiles WHERE owner_user_id=? AND profile_id=?",
            (owner, str(profile_id or "")),
        ).fetchone()
        if row is None:
            raise PaperProfileError("PAPER_PROFILE_NOT_FOUND")
        return row

    def _all_system(self) -> list[dict]:
        return [self._system_profile(item["template_id"]) for item in list_templates()]

    def initialize(self, owner_user_id: str) -> dict:
        owner = _owner_id(owner_user_id)
        with self._lock, self._connection() as conn, conn:
            state = self._ensure_state(conn, owner)
            return self._response_with_connection(conn, owner, state)

    def _response_with_connection(
        self, conn: sqlite3.Connection, owner: str, state: sqlite3.Row
    ) -> dict:
        active_id = str(state["active_profile_id"] or "")
        try:
            active = self._profile_with_connection(conn, owner, active_id)
        except PaperProfileError:
            active_id = f"system:{DEFAULT_SYSTEM_TEMPLATE_ID}"
            active = self._system_profile(DEFAULT_SYSTEM_TEMPLATE_ID)
        rows = conn.execute(
            "SELECT * FROM paper_profiles WHERE owner_user_id=? ORDER BY updated_at DESC, name_key ASC",
            (owner,),
        ).fetchall()
        profiles = [
            {
                key: value
                for key, value in item.items()
                if key != "format_config"
            }
            for item in self._all_system()
        ] + [self._custom_profile(row, include_config=False) for row in rows]
        return {
            "profiles": profiles,
            "active_profile_id": active_id,
            "active_profile": active,
        }

    def _profile_with_connection(
        self, conn: sqlite3.Connection, owner: str, profile_id: str
    ) -> dict:
        if str(profile_id).startswith("system:"):
            return self._system_profile(str(profile_id).split(":", 1)[1])
        return self._custom_profile(self._owned_row(conn, owner, profile_id), include_config=True)

    def response(self, owner_user_id: str) -> dict:
        owner = _owner_id(owner_user_id)
        with self._lock, self._connection() as conn, conn:
            return self._response_with_connection(conn, owner, self._ensure_state(conn, owner))

    def get(self, owner_user_id: str, profile_id: str) -> dict:
        owner = _owner_id(owner_user_id)
        with self._lock, self._connection() as conn:
            return self._profile_with_connection(conn, owner, str(profile_id or ""))

    def create(self, owner_user_id: str, name_value: str, config: dict) -> dict:
        owner = _owner_id(owner_user_id)
        name, name_key = _profile_name(name_value)
        payload, version = _validated_config(config)
        profile_id = f"paper_{secrets.token_hex(8)}"
        now = self._now_int()
        with self._lock, self._connection() as conn, conn:
            self._ensure_state(conn, owner)
            try:
                conn.execute(
                    """INSERT INTO paper_profiles
                       (profile_id, owner_user_id, name, name_key, template_id,
                        config_json, revision, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)""",
                    (profile_id, owner, name, name_key, _template_id(config), payload, now, now),
                )
            except sqlite3.IntegrityError as exc:
                raise PaperProfileError("PAPER_PROFILE_NAME_CONFLICT") from exc
            conn.execute(
                "UPDATE paper_profile_state SET active_profile_id=?, updated_at=? WHERE owner_user_id=?",
                (profile_id, now, owner),
            )
            return self._custom_profile(self._owned_row(conn, owner, profile_id), include_config=True)

    def update(
        self,
        owner_user_id: str,
        profile_id: str,
        name_value: str,
        config: dict,
        expected_revision: int | None = None,
    ) -> dict:
        owner = _owner_id(owner_user_id)
        if str(profile_id).startswith("system:"):
            raise PaperProfileError("PAPER_PROFILE_SYSTEM_LOCKED")
        name, name_key = _profile_name(name_value)
        payload, _version = _validated_config(config)
        now = self._now_int()
        with self._lock, self._connection() as conn, conn:
            row = self._owned_row(conn, owner, profile_id)
            current = int(row["revision"])
            if expected_revision is not None and current != expected_revision:
                raise PaperProfileError("PAPER_PROFILE_REVISION_CONFLICT")
            try:
                updated = conn.execute(
                    """UPDATE paper_profiles SET name=?, name_key=?, config_json=?,
                       template_id=?, revision=revision+1, updated_at=?
                       WHERE owner_user_id=? AND profile_id=? AND revision=?""",
                    (name, name_key, payload, _template_id(config), now, owner, profile_id, current),
                )
            except sqlite3.IntegrityError as exc:
                raise PaperProfileError("PAPER_PROFILE_NAME_CONFLICT") from exc
            if updated.rowcount != 1:
                raise PaperProfileError("PAPER_PROFILE_REVISION_CONFLICT")
            conn.execute(
                "UPDATE paper_profile_state SET active_profile_id=?, updated_at=? WHERE owner_user_id=?",
                (profile_id, now, owner),
            )
            return self._custom_profile(self._owned_row(conn, owner, profile_id), include_config=True)

    def delete(self, owner_user_id: str, profile_id: str) -> dict:
        owner = _owner_id(owner_user_id)
        if str(profile_id).startswith("system:"):
            raise PaperProfileError("PAPER_PROFILE_SYSTEM_LOCKED")
        now = self._now_int()
        with self._lock, self._connection() as conn, conn:
            self._owned_row(conn, owner, profile_id)
            conn.execute(
                "DELETE FROM paper_profiles WHERE owner_user_id=? AND profile_id=?",
                (owner, profile_id),
            )
            state = self._ensure_state(conn, owner)
            active_id = str(state["active_profile_id"] or "")
            if active_id == profile_id:
                active_id = f"system:{DEFAULT_SYSTEM_TEMPLATE_ID}"
                conn.execute(
                    "UPDATE paper_profile_state SET active_profile_id=?, updated_at=? WHERE owner_user_id=?",
                    (active_id, now, owner),
                )
            return self._response_with_connection(
                conn,
                owner,
                conn.execute(
                    "SELECT * FROM paper_profile_state WHERE owner_user_id=?", (owner,)
                ).fetchone(),
            )

    def select(self, owner_user_id: str, profile_id: str) -> dict:
        owner = _owner_id(owner_user_id)
        value = str(profile_id or "").strip()
        now = self._now_int()
        with self._lock, self._connection() as conn, conn:
            self._ensure_state(conn, owner)
            self._profile_with_connection(conn, owner, value)
            conn.execute(
                "UPDATE paper_profile_state SET active_profile_id=?, updated_at=? WHERE owner_user_id=?",
                (value, now, owner),
            )
            return self._response_with_connection(
                conn,
                owner,
                conn.execute(
                    "SELECT * FROM paper_profile_state WHERE owner_user_id=?", (owner,)
                ).fetchone(),
            )


__all__ = ["PaperProfileError", "PaperProfileStore", "paper_profile_database_path"]
