"""Account-scoped paper formatting profiles.

The paper domain owns this store so WPS only adapts the local Control API.  A
profile is a validated copy of a built-in paper template; recognition patterns,
flow order, pagination and section rules are deliberately not editable by the
settings page.
"""

from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import threading
import time
from typing import Iterator

from docxtool.profile_identity import (
    MAX_PROFILE_NAME_CHARS,
    ProfileIdentityError,
    normalize_owner_id,
    normalize_profile_name,
)

from .errors import PaperProfileError, PaperTemplateError
from .format_settings import (
    EDITABLE_GLOBAL_SETTINGS,
    EDITABLE_HEADER_SETTINGS,
    EDITABLE_STYLE_EXTRA,
    EDITABLE_STYLE_PROPERTIES,
    invalid_profile_config,
    parse_complete_profile,
    validate_editable_value as _validate_editable_value,
)
from .templates import DEFAULT_PAPER_TEMPLATE_ID, list_templates, template_mapping
from .infra.logging_utils import log_event
from docxtool.logging_evidence import failure_description, failure_facts


MAX_PROFILE_CONFIG_BYTES = 256 * 1024
PROFILE_SCHEMA_VERSION = 2
# These fingerprints identify the shipped contracts that existed before the
# current templates gained their structural/layout rules.  The fingerprint is
# an immutable projection: editable settings and editable style values are
# removed, while their containers disappear when nothing immutable remains.
_LEGACY_CONTRACT_FINGERPRINTS = {
    ("xizheng", "1.1.0"): "e56907b9ce7a24962db9990a8f166c1711c448a3e192350855ffc6a6f84ee33a",
    ("science_general", "1.0.0"): "5f8b9d710f25661e5e6b5c83c46eb887fed7e8429a90dead4704a1af2472792d",
}


def _xdg_state_root(state_home: str, home: Path) -> Path:
    """Resolve an absolute XDG_STATE_HOME or the standard per-user fallback."""
    candidate = Path(str(state_home or "").strip()) if str(state_home or "").strip() else None
    if candidate is not None and candidate.is_absolute():
        return candidate
    return home / ".local" / "state"


def paper_profile_database_path() -> Path:
    override = os.environ.get("DOCXTOOL_HOME", "").strip()
    if override:
        root = Path(override)
    elif os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        if not local_app_data:
            raise PaperProfileError("PAPER_PROFILE_DATABASE_FAILED")
        root = Path(local_app_data) / "DocxTool"
    else:
        state_root = _xdg_state_root(os.environ.get("XDG_STATE_HOME", ""), Path.home())
        root = state_root / "DocxTool"
    return root / "paper" / "paper_profiles.db"


def _owner_id(value: str) -> str:
    """Compatibility adapter retaining the Paper account error contract."""
    try:
        return normalize_owner_id(value)
    except ProfileIdentityError as exc:
        raise PaperProfileError("PAPER_PROFILE_ACCOUNT_REQUIRED") from exc


def _profile_name(value: str) -> tuple[str, str]:
    """Compatibility adapter retaining Paper template-name errors."""
    try:
        return normalize_profile_name(value, max_length=MAX_PROFILE_NAME_CHARS)
    except ProfileIdentityError as exc:
        code = {
            "required": "PAPER_PROFILE_NAME_REQUIRED",
            "too_long": "PAPER_PROFILE_NAME_TOO_LONG",
        }[str(exc)]
        raise PaperProfileError(code) from exc


def _template_id(config: dict) -> str:
    value = config.get("template_id")
    if not isinstance(value, str) or not value.strip():
        raise PaperProfileError("PAPER_PROFILE_TEMPLATE_REQUIRED")
    return value.strip()


def _mask_editable_values(config: dict) -> dict:
    """Project a legacy config onto the immutable template contract."""

    masked = deepcopy(config)
    global_settings = masked.get("global_settings")
    if isinstance(global_settings, dict):
        for key in EDITABLE_GLOBAL_SETTINGS:
            global_settings.pop(key, None)
        header = global_settings.get("header")
        if isinstance(header, dict):
            for key in EDITABLE_HEADER_SETTINGS:
                header.pop(key, None)
            if not header:
                global_settings.pop("header", None)

    style_rules = masked.get("style_rules")
    if isinstance(style_rules, dict):
        for rule in style_rules.values():
            if not isinstance(rule, dict):
                continue
            properties = rule.get("properties")
            if isinstance(properties, dict):
                for key in EDITABLE_STYLE_PROPERTIES:
                    properties.pop(key, None)
                if not properties:
                    rule.pop("properties", None)
            extra = rule.get("extra")
            if isinstance(extra, dict):
                for key in EDITABLE_STYLE_EXTRA:
                    extra.pop(key, None)
                if not extra:
                    rule.pop("extra", None)
    return masked


def _contract_fingerprint(config: object) -> str | None:
    if not isinstance(config, dict):
        return None
    try:
        payload = json.dumps(
            _mask_editable_values(config),
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
    except (TypeError, ValueError):
        return None
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _profile_contract_metadata(config: dict) -> tuple[int, str, str]:
    """Return the stable schema/template metadata stored beside one custom profile."""

    template_version = str(config.get("version", "") or "")
    fingerprint = _contract_fingerprint(config)
    if not template_version or not fingerprint:
        raise invalid_profile_config()
    return PROFILE_SCHEMA_VERSION, template_version, fingerprint


def _migrate_legacy_config(
    config: object,
    stored_template_id: str,
    *,
    stored_schema_version: int = 1,
    stored_template_version: str = "",
    stored_contract_fingerprint: str = "",
) -> dict | None:
    """Rebase a verified older formatting overlay onto the current shipped template."""

    if not isinstance(config, dict):
        return None
    template_id = config.get("template_id")
    version = config.get("version")
    if template_id != stored_template_id or not isinstance(version, str):
        return None
    actual_fingerprint = _contract_fingerprint(config)
    known_legacy = _LEGACY_CONTRACT_FINGERPRINTS.get((template_id, version))
    matches_known_legacy = (
        known_legacy is not None and actual_fingerprint == known_legacy
    )
    metadata_verified = bool(stored_contract_fingerprint) and (
        stored_template_version == version
        and stored_contract_fingerprint == actual_fingerprint
    )
    if not metadata_verified and not matches_known_legacy:
        return None

    # Schema-v1/known legacy profiles stored outline levels as zero-based values.
    # Schema-v2 profiles already use the public one-based contract; a later
    # template-version rebase must preserve those values instead of incrementing
    # them again.
    migrate_zero_based_outline = stored_schema_version < PROFILE_SCHEMA_VERSION or matches_known_legacy

    try:
        baseline = template_mapping(template_id)
        migrated = deepcopy(baseline)
        source_global = config.get("global_settings")
        target_global = migrated.get("global_settings")
        if not isinstance(source_global, dict) or not isinstance(target_global, dict):
            return None

        for key in EDITABLE_GLOBAL_SETTINGS:
            if key in source_global and key in target_global:
                value = source_global[key]
                _validate_editable_value(key, value)
                target_global[key] = deepcopy(value)

        source_header = source_global.get("header")
        target_header = target_global.get("header")
        if isinstance(source_header, dict) and isinstance(target_header, dict):
            for key in EDITABLE_HEADER_SETTINGS:
                if key in source_header and key in target_header:
                    value = source_header[key]
                    _validate_editable_value(key, value)
                    target_header[key] = deepcopy(value)

        source_styles = config.get("style_rules")
        target_styles = migrated.get("style_rules")
        if not isinstance(source_styles, dict) or not isinstance(target_styles, dict):
            return None
        for node, source_rule in source_styles.items():
            target_rule = target_styles.get(node)
            # A current template may add a style node that did not exist in
            # the legacy contract.  It stays at the current default; only
            # values belonging to a node retained by the current template
            # can be carried forward.
            if target_rule is None:
                continue
            if not isinstance(source_rule, dict) or not isinstance(target_rule, dict):
                return None

            source_properties = source_rule.get("properties", {})
            target_properties = target_rule.setdefault("properties", {})
            if not isinstance(source_properties, dict) or not isinstance(target_properties, dict):
                return None
            for key, value in source_properties.items():
                if key in EDITABLE_STYLE_PROPERTIES:
                    if key == "outline_level" and value is not None and migrate_zero_based_outline:
                        if (
                            not isinstance(value, int)
                            or isinstance(value, bool)
                            or not 0 <= value <= 8
                        ):
                            return None
                        value += 1
                    _validate_editable_value(key, value)
                    target_properties[key] = deepcopy(value)

            source_extra = source_rule.get("extra", {})
            target_extra = target_rule.setdefault("extra", {})
            if not isinstance(source_extra, dict) or not isinstance(target_extra, dict):
                return None
            for key, value in source_extra.items():
                if key in EDITABLE_STYLE_EXTRA:
                    _validate_editable_value(key, value)
                    target_extra[key] = deepcopy(value)

        payload, _version = _validated_config(migrated)
        return json.loads(payload)
    except (PaperTemplateError, PaperProfileError, TypeError, ValueError):
        return None


def _validated_config(config: object) -> tuple[str, str]:
    if not isinstance(config, dict):
        raise PaperProfileError("PAPER_PROFILE_CONFIG_INVALID")
    template_id = _template_id(config)
    try:
        # The shipped template is the sole authority for recognition, flow,
        # pagination, and style-node structure.  Only the explicit formatting
        # overlay is copied from the client payload.
        baseline = template_mapping(template_id)
        canonical, parsed = parse_complete_profile(config, baseline)
    except (PaperTemplateError, PaperProfileError) as exc:
        if isinstance(exc, PaperProfileError):
            raise
        raise PaperProfileError("PAPER_PROFILE_CONFIG_INVALID") from exc
    payload = json.dumps(canonical, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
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
                    profile_schema_version INTEGER NOT NULL DEFAULT 2,
                    template_version TEXT NOT NULL DEFAULT '',
                    contract_fingerprint TEXT NOT NULL DEFAULT '',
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
            columns = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(paper_profiles)").fetchall()
            }
            if "profile_schema_version" not in columns:
                conn.execute(
                    "ALTER TABLE paper_profiles ADD COLUMN profile_schema_version INTEGER NOT NULL DEFAULT 1"
                )
            if "template_version" not in columns:
                conn.execute(
                    "ALTER TABLE paper_profiles ADD COLUMN template_version TEXT NOT NULL DEFAULT ''"
                )
            if "contract_fingerprint" not in columns:
                conn.execute(
                    "ALTER TABLE paper_profiles ADD COLUMN contract_fingerprint TEXT NOT NULL DEFAULT ''"
                )
            yield conn
        except PaperProfileError:
            raise
        except (OSError, sqlite3.Error) as exc:
            log_event(
                "paper.profile.database.failed.diagnostic", level="DEBUG",
                stage="sqlite_transaction", reason_summary=failure_description(exc),
                **failure_facts(exc),
            )
            log_event(
                "paper.profile.database.failed", level="ERROR",
                reason_summary=failure_description(exc),
            )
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
            (owner, f"system:{DEFAULT_PAPER_TEMPLATE_ID}", now),
        )
        return conn.execute(
            "SELECT * FROM paper_profile_state WHERE owner_user_id=?", (owner,)
        ).fetchone()

    def _row_config(self, conn: sqlite3.Connection, row: sqlite3.Row) -> tuple[dict, sqlite3.Row]:
        try:
            config = json.loads(row["config_json"])
            stored_schema_version = int(row["profile_schema_version"] or 1)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            log_event(
                "paper.profile.record.decode.failed.diagnostic", level="DEBUG",
                stage="profile_config_readback", reason_summary=failure_description(exc),
                **failure_facts(exc),
            )
            log_event("paper.profile.record.decode.failed", level="ERROR",
                      reason_summary="数据库中已有模板配置无法解码或校验")
            raise PaperProfileError("PAPER_PROFILE_DATABASE_FAILED") from exc
        if stored_schema_version > PROFILE_SCHEMA_VERSION:
            log_event(
                "paper.profile.schema.unsupported",
                level="ERROR",
                stage="profile_schema_check",
                reason_summary="数据库中的论文模板记录版本高于当前客户端支持版本，保留原记录并拒绝加载",
            )
            raise PaperProfileError("PAPER_PROFILE_DATABASE_FAILED")

        try:
            payload, _version = _validated_config(config)
            canonical = json.loads(payload)
            if canonical.get("template_id") != row["template_id"]:
                raise invalid_profile_config()
            if canonical != config:
                raise invalid_profile_config()
            metadata = _profile_contract_metadata(canonical)
            stored_metadata = (
                stored_schema_version,
                str(row["template_version"] or ""),
                str(row["contract_fingerprint"] or ""),
            )
            if stored_metadata != metadata:
                conn.execute(
                    """UPDATE paper_profiles
                       SET profile_schema_version=?, template_version=?, contract_fingerprint=?
                       WHERE owner_user_id=? AND profile_id=?""",
                    (
                        metadata[0],
                        metadata[1],
                        metadata[2],
                        row["owner_user_id"],
                        row["profile_id"],
                    ),
                )
                refreshed = conn.execute(
                    "SELECT * FROM paper_profiles WHERE owner_user_id=? AND profile_id=?",
                    (row["owner_user_id"], row["profile_id"]),
                ).fetchone()
                if refreshed is None:
                    raise PaperProfileError("PAPER_PROFILE_DATABASE_FAILED")
                row = refreshed
            return canonical, row
        except (PaperTemplateError, PaperProfileError) as exc:
            current_template = template_mapping(str(row["template_id"]))
            current_template_version = str(current_template.get("version", "") or "")
            if (
                stored_schema_version >= PROFILE_SCHEMA_VERSION
                and str(row["template_version"] or "") == current_template_version
            ):
                log_event(
                    "paper.profile.record.validation.failed.diagnostic",
                    level="DEBUG",
                    stage="profile_config_readback",
                    reason_summary=failure_description(exc),
                    **failure_facts(exc),
                )
                log_event(
                    "paper.profile.record.validation.failed",
                    level="ERROR",
                    reason_summary="数据库中已保存的论文模板与当前模板契约不一致，保留原记录并拒绝加载",
                )
                raise PaperProfileError("PAPER_PROFILE_DATABASE_FAILED") from exc
            migrated = _migrate_legacy_config(
                config,
                str(row["template_id"]),
                stored_schema_version=stored_schema_version,
                stored_template_version=str(row["template_version"] or ""),
                stored_contract_fingerprint=str(row["contract_fingerprint"] or ""),
            )
            if migrated is None:
                log_event(
                    "paper.profile.legacy_migration.failed.diagnostic",
                    level="DEBUG",
                    stage="legacy_profile_migration",
                    reason_summary=failure_description(exc),
                    **failure_facts(exc),
                )
                log_event(
                    "paper.profile.legacy_migration.failed",
                    level="WARNING",
                    reason_summary="旧版论文模板配置无法安全迁移，保留原记录并拒绝加载",
                )
                raise PaperProfileError("PAPER_PROFILE_DATABASE_FAILED") from exc

            payload, _version = _validated_config(migrated)
            migrated = json.loads(payload)
            metadata = _profile_contract_metadata(migrated)
            try:
                updated = conn.execute(
                    """UPDATE paper_profiles SET config_json=?, template_id=?,
                       profile_schema_version=?, template_version=?, contract_fingerprint=?,
                       revision=revision+1, updated_at=?
                       WHERE owner_user_id=? AND profile_id=? AND revision=?""",
                    (
                        payload,
                        migrated["template_id"],
                        metadata[0],
                        metadata[1],
                        metadata[2],
                        self._now_int(),
                        row["owner_user_id"],
                        row["profile_id"],
                        int(row["revision"]),
                    ),
                )
            except (OSError, sqlite3.Error) as update_exc:
                log_event(
                    "paper.profile.legacy_migration.update.failed.diagnostic",
                    level="DEBUG",
                    stage="legacy_profile_migration_update",
                    reason_summary=failure_description(update_exc),
                    **failure_facts(update_exc),
                )
                log_event(
                    "paper.profile.legacy_migration.update.failed",
                    level="ERROR",
                    reason_summary="旧版论文模板迁移写回数据库失败，保留原记录并拒绝加载",
                )
                raise PaperProfileError("PAPER_PROFILE_DATABASE_FAILED") from update_exc
            if updated.rowcount != 1:
                log_event(
                    "paper.profile.legacy_migration.update.conflict",
                    level="WARNING",
                    stage="legacy_profile_migration_update",
                    reason_summary="旧版论文模板迁移期间记录已变化，保留原记录并拒绝加载",
                )
                raise PaperProfileError("PAPER_PROFILE_DATABASE_FAILED") from exc
            migrated_row = conn.execute(
                "SELECT * FROM paper_profiles WHERE owner_user_id=? AND profile_id=?",
                (row["owner_user_id"], row["profile_id"]),
            ).fetchone()
            if migrated_row is None:
                log_event(
                    "paper.profile.legacy_migration.readback.failed",
                    level="ERROR",
                    stage="legacy_profile_migration_readback",
                    reason_summary="旧版论文模板迁移后未能重新读取记录，保留原记录并拒绝加载",
                )
                raise PaperProfileError("PAPER_PROFILE_DATABASE_FAILED") from exc
            return migrated, migrated_row

    def _custom_profile(
        self, conn: sqlite3.Connection, row: sqlite3.Row, *, include_config: bool
    ) -> dict:
        config, row = self._row_config(conn, row)
        result = {
            "profile_id": row["profile_id"],
            "name": row["name"],
            "is_system": False,
            "template_id": row["template_id"],
            "version": str(config.get("version", "")),
            "revision": int(row["revision"]),
        }
        if include_config:
            result["format_config"] = config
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
        # An invalid active profile is a storage/configuration error.  Do not
        # silently switch templates because that would hide a tampered
        # template contract or make a failed profile appear valid.
        active = self._profile_with_connection(conn, owner, active_id)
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
        ] + [self._custom_profile(conn, row, include_config=False) for row in rows]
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
        return self._custom_profile(
            conn, self._owned_row(conn, owner, profile_id), include_config=True
        )

    def response(self, owner_user_id: str) -> dict:
        owner = _owner_id(owner_user_id)
        with self._lock, self._connection() as conn, conn:
            return self._response_with_connection(conn, owner, self._ensure_state(conn, owner))

    def get(self, owner_user_id: str, profile_id: str) -> dict:
        owner = _owner_id(owner_user_id)
        with self._lock, self._connection() as conn, conn:
            return self._profile_with_connection(conn, owner, str(profile_id or ""))

    def create(self, owner_user_id: str, name_value: str, config: dict) -> dict:
        owner = _owner_id(owner_user_id)
        name, name_key = _profile_name(name_value)
        payload, _version = _validated_config(config)
        canonical = json.loads(payload)
        metadata = _profile_contract_metadata(canonical)
        profile_id = f"paper_{secrets.token_hex(8)}"
        now = self._now_int()
        with self._lock, self._connection() as conn, conn:
            self._ensure_state(conn, owner)
            try:
                conn.execute(
                    """INSERT INTO paper_profiles
                       (profile_id, owner_user_id, name, name_key, template_id,
                        config_json, profile_schema_version, template_version,
                        contract_fingerprint, revision, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)""",
                    (
                        profile_id,
                        owner,
                        name,
                        name_key,
                        canonical["template_id"],
                        payload,
                        metadata[0],
                        metadata[1],
                        metadata[2],
                        now,
                        now,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise PaperProfileError("PAPER_PROFILE_NAME_CONFLICT") from exc
            return self._custom_profile(
                conn, self._owned_row(conn, owner, profile_id), include_config=True
            )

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
        canonical = json.loads(payload)
        metadata = _profile_contract_metadata(canonical)
        now = self._now_int()
        with self._lock, self._connection() as conn, conn:
            row = self._owned_row(conn, owner, profile_id)
            if canonical["template_id"] != str(row["template_id"]):
                raise invalid_profile_config()
            current = int(row["revision"])
            if expected_revision is not None and current != expected_revision:
                raise PaperProfileError("PAPER_PROFILE_REVISION_CONFLICT")
            try:
                updated = conn.execute(
                    """UPDATE paper_profiles SET name=?, name_key=?, config_json=?,
                       template_id=?, profile_schema_version=?, template_version=?,
                       contract_fingerprint=?, revision=revision+1, updated_at=?
                       WHERE owner_user_id=? AND profile_id=? AND revision=?""",
                    (
                        name,
                        name_key,
                        payload,
                        canonical["template_id"],
                        metadata[0],
                        metadata[1],
                        metadata[2],
                        now,
                        owner,
                        profile_id,
                        current,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise PaperProfileError("PAPER_PROFILE_NAME_CONFLICT") from exc
            if updated.rowcount != 1:
                raise PaperProfileError("PAPER_PROFILE_REVISION_CONFLICT")
            return self._custom_profile(
                conn, self._owned_row(conn, owner, profile_id), include_config=True
            )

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
                active_id = f"system:{DEFAULT_PAPER_TEMPLATE_ID}"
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
