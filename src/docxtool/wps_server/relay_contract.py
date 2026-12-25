"""Versioned public recognition receipt; no document contents or credentials."""
from __future__ import annotations

import re

SUMMARY_SCHEMA = "wps-recognition-relay-v2"
SUMMARY_CAPABILITY = "recognition_relay_schema"
_NONCE = re.compile(r"[0-9a-f]{32}")


def valid_relay_summary(payload) -> bool:
    return (type(payload) is dict
            and set(payload) == {"schema_version", "kind", "nonce", "paragraph_count"}
            and payload["schema_version"] == SUMMARY_SCHEMA
            and payload["kind"] in ("official", "paper")
            and isinstance(payload["nonce"], str) and _NONCE.fullmatch(payload["nonce"]) is not None
            and type(payload["paragraph_count"]) is int and 0 <= payload["paragraph_count"] <= 1000000)
