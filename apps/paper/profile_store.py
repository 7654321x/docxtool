"""Account-scoped paper formatting profiles.

The paper domain owns this store so WPS only adapts the local Control API.  A
profile is a validated copy of a built-in paper template; recognition patterns,
flow order, pagination and section rules are deliberately not editable by the
settings page.
"""

from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
import json
import math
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
from .templates import DEFAULT_PAPER_TEMPLATE_ID, list_templates, template_mapping


MAX_PROFILE_NAME_CHARS = 80
MAX_PROFILE_CONFIG_BYTES = 256 * 1024
# A custom profile is a formatting overlay on one shipped template.  These
# names are intentionally finite: flow/recognition/pagination contracts stay
# owned by the system template and cannot be introduced by a client payload.
_EDITABLE_GLOBAL_SETTINGS = frozenset(
    {
        "page_size",
        "orientation",
        "margin_top",
        "margin_bottom",
        "margin_left",
        "margin_right",
        "western_font",
        "digit_font",
        "formula_font",
        "header_distance",
        "footer_distance",
        "page_number_font",
        "page_number_font_size",
        "page_number_alignment",
    }
)
_EDITABLE_HEADER_SETTINGS = frozenset(
    {
        "enabled",
        "odd_text",
        "even_text",
        "font",
        "font_size",
        "odd_alignment",
        "even_alignment",
        "first_page",
        "even_odd",
    }
)
_EDITABLE_STYLE_PROPERTIES = frozenset(
    {
        "font",
        "font_size",
        "bold",
        "alignment",
        "first_line_indent",
        "left_indent",
        "line_spacing",
        "space_before",
        "space_after",
        "blank_before",
        "blank_after",
        "numbering_format",
        "numbering_type",
        "outline_level",
        "leader",
    }
)
_EDITABLE_STYLE_EXTRA = frozenset({"hanging_indent"})
_VALID_ALIGNMENTS = frozenset({"左对齐", "右对齐", "居中", "两端对齐"})
_VALID_ORIENTATIONS = frozenset({"纵向", "横向"})
_VALID_NUMBERING_TYPES = frozenset({"中文", "阿拉伯"})
_VALID_LEADERS = frozenset({"点线", "空格"})
_VALID_FONT_SIZES = frozenset(
    {
        "初号",
        "小初",
        "一号",
        "小一",
        "二号",
        "小二",
        "三号",
        "小三",
        "四号",
        "小四",
        "五号",
        "小五",
        "六号",
        "小六",
        "七号",
        "八号",
    }
)
_NUMBER_RE = re.compile(r"^-?(?:\d+\.?\d*|\.\d+)$")
_PHYSICAL_LENGTH_RE = re.compile(
    r"^-?(?:\d+\.?\d*|\.\d+)\s*(?:磅|pt|point|cm|厘米|公分)$",
    re.IGNORECASE,
)
_PARAGRAPH_INDENT_RE = re.compile(
    r"^-?(?:\d+\.?\d*|\.\d+)\s*(?:字符|字元|char(?:acter)?|磅|pt|point|cm|厘米|公分)$",
    re.IGNORECASE,
)
_PARAGRAPH_SPACING_RE = re.compile(
    r"^-?(?:\d+\.?\d*|\.\d+)\s*(?:行|line|磅|pt|point)$",
    re.IGNORECASE,
)
_BLANK_SPACING_RE = re.compile(
    r"^-?(?:\d+\.?\d*|\.\d+)\s*(?:cm|厘米|公分|行|line)$",
    re.IGNORECASE,
)
_LINE_SPACING_RE = re.compile(
    r"^-?(?:\d+\.?\d*|\.\d+)\s*(?:倍|行|line|磅|pt|point)$",
    re.IGNORECASE,
)


def _finite_number(value: object, *, minimum: float = 0.0, maximum: float = 100.0) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        amount = float(value)
    elif isinstance(value, str) and _NUMBER_RE.fullmatch(value.strip()):
        amount = float(value.strip())
    else:
        return False
    return math.isfinite(amount) and minimum <= amount <= maximum


def _valid_unit_length(
    value: object,
    pattern: re.Pattern[str],
    *,
    minimum: float = 0.0,
    maximum: float = 100.0,
) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        amount = float(value)
        return math.isfinite(amount) and minimum <= amount <= maximum
    if not isinstance(value, str):
        return False
    text = value.strip()
    if not pattern.fullmatch(text):
        return False
    amount_match = re.match(r"^-?(?:\d+\.?\d*|\.\d+)", text)
    assert amount_match is not None
    amount = float(amount_match.group(0))
    return math.isfinite(amount) and minimum <= amount <= maximum


def _valid_physical_length(value: object, *, minimum: float = 0.0, maximum: float = 100.0) -> bool:
    return isinstance(value, str) and _valid_unit_length(
        value, _PHYSICAL_LENGTH_RE, minimum=minimum, maximum=maximum
    )


def _valid_paragraph_indent(value: object) -> bool:
    return _valid_unit_length(value, _PARAGRAPH_INDENT_RE)


def _valid_paragraph_spacing(value: object) -> bool:
    return _valid_unit_length(value, _PARAGRAPH_SPACING_RE)


def _valid_blank_spacing(value: object) -> bool:
    return _valid_unit_length(value, _BLANK_SPACING_RE)


def _validate_editable_value(key: str, value: object) -> None:
    valid = False
    if key == "page_size":
        valid = value == "A4"
    elif key == "orientation":
        valid = value in _VALID_ORIENTATIONS
    elif key in {"alignment", "page_number_alignment", "odd_alignment", "even_alignment"}:
        valid = value in _VALID_ALIGNMENTS
    elif key in {"font", "western_font", "digit_font", "formula_font", "page_number_font"}:
        valid = isinstance(value, str) and bool(value.strip()) and len(value.strip()) <= 120
    elif key == "font_size" or key in {"page_number_font_size", "header_font_size"}:
        valid = value in _VALID_FONT_SIZES or _finite_number(value, minimum=1.0, maximum=100.0) or (
            isinstance(value, str)
            and _PHYSICAL_LENGTH_RE.fullmatch(value.strip()) is not None
            and _valid_physical_length(value, minimum=1.0, maximum=100.0)
        )
    elif key == "line_spacing":
        valid = _finite_number(value, minimum=0.1, maximum=100.0)
        if not valid and isinstance(value, str):
            match = _LINE_SPACING_RE.fullmatch(value.strip())
            if match is not None:
                amount = float(re.match(r"^-?(?:\d+\.?\d*|\.\d+)", value.strip()).group(0))
                valid = math.isfinite(amount) and 0.1 <= amount <= 100.0
    elif key in {
        "margin_top",
        "margin_bottom",
        "margin_left",
        "margin_right",
        "header_distance",
        "footer_distance",
    }:
        valid = _valid_physical_length(value)
    elif key in {
        "first_line_indent",
        "left_indent",
        "hanging_indent",
    }:
        valid = _valid_paragraph_indent(value)
    elif key in {
        "space_before",
        "space_after",
    }:
        valid = _valid_paragraph_spacing(value)
    elif key in {
        "blank_before",
        "blank_after",
    }:
        valid = _valid_blank_spacing(value)
    elif key == "outline_level":
        valid = value is None or (
            isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 8
        )
    elif key == "bold" or key in {"enabled", "first_page", "even_odd"}:
        valid = isinstance(value, bool)
    elif key == "numbering_type":
        valid = value in _VALID_NUMBERING_TYPES
    elif key == "leader":
        valid = value in _VALID_LEADERS
    elif key == "numbering_format":
        valid = isinstance(value, str) and len(value) <= 80
    elif key in {"odd_text", "even_text"}:
        valid = isinstance(value, str) and len(value) <= 200
    if not valid:
        raise _reject_config()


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


def _reject_config() -> PaperProfileError:
    """Return one stable error for malformed or immutable config changes."""

    return PaperProfileError("PAPER_PROFILE_CONFIG_INVALID")


def _assert_same_keys(value: object, baseline: object) -> None:
    if not isinstance(value, dict) or not isinstance(baseline, dict):
        raise _reject_config()
    if set(value) != set(baseline):
        raise _reject_config()


def _merge_editable_config(config: dict, baseline: dict) -> dict:
    """Validate an overlay and return the canonical template-based mapping."""

    _assert_same_keys(config, baseline)
    if config.get("template_id") != baseline.get("template_id"):
        raise _reject_config()
    for key in ("name", "version", "flow_rules", "heading_rules"):
        if config.get(key) != baseline.get(key):
            raise _reject_config()

    merged = deepcopy(baseline)
    incoming_global = config["global_settings"]
    baseline_global = baseline["global_settings"]
    _assert_same_keys(incoming_global, baseline_global)
    for key, expected in baseline_global.items():
        actual = incoming_global[key]
        if key not in _EDITABLE_GLOBAL_SETTINGS and key != "header":
            if actual != expected:
                raise _reject_config()
        elif key in _EDITABLE_GLOBAL_SETTINGS:
            _validate_editable_value(key, actual)
            merged["global_settings"][key] = deepcopy(actual)

    baseline_header = baseline_global.get("header")
    if baseline_header is not None:
        incoming_header = incoming_global.get("header")
        _assert_same_keys(incoming_header, baseline_header)
        for key, expected in baseline_header.items():
            actual = incoming_header[key]
            if key not in _EDITABLE_HEADER_SETTINGS and actual != expected:
                raise _reject_config()
            if key in _EDITABLE_HEADER_SETTINGS:
                _validate_editable_value(key, actual)
                merged["global_settings"]["header"][key] = deepcopy(actual)

    incoming_styles = config["style_rules"]
    baseline_styles = baseline["style_rules"]
    _assert_same_keys(incoming_styles, baseline_styles)
    for node, baseline_rule in baseline_styles.items():
        incoming_rule = incoming_styles[node]
        if not isinstance(incoming_rule, dict):
            raise _reject_config()
        baseline_rule_keys = set(baseline_rule)
        allowed_rule_keys = baseline_rule_keys | {"properties", "extra"}
        if not baseline_rule_keys.issubset(incoming_rule) or not set(incoming_rule).issubset(allowed_rule_keys):
            raise _reject_config()
        for key, expected in baseline_rule.items():
            if key not in {"properties", "extra"} and incoming_rule[key] != expected:
                raise _reject_config()

        baseline_properties = baseline_rule.get("properties", {})
        incoming_properties = incoming_rule.get("properties", {})
        if not isinstance(incoming_properties, dict):
            raise _reject_config()
        if not set(baseline_properties).issubset(incoming_properties):
            raise _reject_config()
        if not set(incoming_properties).issubset(_EDITABLE_STYLE_PROPERTIES | set(baseline_properties)):
            raise _reject_config()
        for key, actual in incoming_properties.items():
            expected = baseline_properties.get(key)
            if key not in _EDITABLE_STYLE_PROPERTIES and actual != expected:
                raise _reject_config()
            if key in _EDITABLE_STYLE_PROPERTIES:
                _validate_editable_value(key, actual)
                merged["style_rules"][node].setdefault("properties", {})[key] = deepcopy(actual)

        baseline_extra = baseline_rule.get("extra", {})
        incoming_extra = incoming_rule.get("extra", {})
        if not isinstance(incoming_extra, dict):
            raise _reject_config()
        if not set(baseline_extra).issubset(incoming_extra):
            raise _reject_config()
        if not set(incoming_extra).issubset(_EDITABLE_STYLE_EXTRA | set(baseline_extra)):
            raise _reject_config()
        for key, actual in incoming_extra.items():
            expected = baseline_extra.get(key)
            if key not in _EDITABLE_STYLE_EXTRA and actual != expected:
                raise _reject_config()
            if key in _EDITABLE_STYLE_EXTRA:
                _validate_editable_value(key, actual)
                merged["style_rules"][node].setdefault("extra", {})[key] = deepcopy(actual)
    return merged


def _validated_config(config: object) -> tuple[str, str]:
    if not isinstance(config, dict):
        raise PaperProfileError("PAPER_PROFILE_CONFIG_INVALID")
    template_id = _template_id(config)
    try:
        # The shipped template is the sole authority for recognition, flow,
        # pagination, and style-node structure.  Only the explicit formatting
        # overlay is copied from the client payload.
        baseline = template_mapping(template_id)
        canonical = _merge_editable_config(config, baseline)
        parsed = load_template_config_from_mapping(
            canonical, source_path="<paper-profile>"
        )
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
            (owner, f"system:{DEFAULT_PAPER_TEMPLATE_ID}", now),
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
            payload, _version = _validated_config(config)
            if config.get("template_id") != row["template_id"]:
                raise _reject_config()
            if json.loads(payload) != config:
                raise _reject_config()
        except (PaperTemplateError, PaperProfileError) as exc:
            raise PaperProfileError("PAPER_PROFILE_DATABASE_FAILED") from exc
        return config

    def _custom_profile(self, row: sqlite3.Row, *, include_config: bool) -> dict:
        config = self._row_config(row)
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
            if _template_id(config) != str(row["template_id"]):
                raise _reject_config()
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
