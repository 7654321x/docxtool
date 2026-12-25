"""Round-trip recognized document models while keeping native objects local."""
from __future__ import annotations

import base64
from dataclasses import fields, is_dataclass
from enum import Enum
import gzip
import json
import math
from uuid import uuid4

from docxtool.wps_server.relay_contract import SUMMARY_SCHEMA, valid_relay_summary

from .public_api import PublicApiError


def _relay_payload(api, payload):
    try:
        return api.relay_recognition(payload)
    except PublicApiError as exc:
        if exc.status == 413:
            raise RuntimeError("WPS_RELAY_TOO_LARGE") from exc
        if exc.status == 429:
            raise RuntimeError("WPS_RELAY_RATE_LIMITED") from exc
        raise


def relay_summary_receipt(paragraph_count, kind, api):
    """Perform the negotiated receipt, using only immutable request metadata."""
    if api is None or getattr(api, "recognition_relay_schema", None) != SUMMARY_SCHEMA:
        raise RuntimeError("WPS_PUBLIC_SERVER_UNAVAILABLE")
    expected = {"schema_version": SUMMARY_SCHEMA, "kind": kind, "nonce": uuid4().hex,
                "paragraph_count": paragraph_count}
    if not valid_relay_summary(expected):
        raise RuntimeError("WPS_RELAY_SERIALIZATION_FAILED")
    result = _relay_payload(api, dict(expected))
    if not valid_relay_summary(result) or result != expected:
        raise RuntimeError("WPS_RELAY_RESPONSE_INVALID")


def relay_recognition(document, kind, api):
    if api is None:
        raise RuntimeError("WPS_PUBLIC_SERVER_UNAVAILABLE")
    if getattr(api, "recognition_relay_schema", None) == SUMMARY_SCHEMA:
        paragraphs = getattr(document, "paragraphs", None)
        if type(paragraphs) is not list:
            raise RuntimeError("WPS_RELAY_SERIALIZATION_FAILED")
        relay_summary_receipt(len(paragraphs), kind, api)
        # The current server only validates and echoes the request. Keep the
        # recognized model local once a compatible server confirms the nonce.
        return document
    objects = []
    seen = {}

    def local(value):
        identity = id(value)
        if identity not in seen:
            seen[identity] = len(objects)
            objects.append(value)
        return seen[identity]

    def encode(value, stack, *, private=False):
        if private:
            return {"t": "local", "i": local(value)}
        if isinstance(value, Enum):
            return {"t": "enum", "i": local(value), "v": encode(value.value, stack)}
        if value is None or type(value) in (bool, int, str):
            return value
        if type(value) is float and math.isfinite(value):
            return value
        identity = id(value)
        if identity in stack:
            return {"t": "local", "i": local(value)}
        if is_dataclass(value) and not isinstance(value, type):
            if identity in seen:
                return {"t": "local", "i": seen[identity]}
            i = local(value)
            return {"t": "dataclass", "i": i, "v": {
                f.name: encode(getattr(value, f.name), stack | {identity},
                               private=f.name in {"filepath", "source_document"})
                for f in fields(value)
            }}
        if type(value) is list:
            if identity in seen:
                return {"t": "local", "i": seen[identity]}
            i = local(value)
            return {"t": "list", "i": i, "v": [encode(v, stack | {identity}) for v in value]}
        if type(value) is tuple:
            return {"t": "tuple", "v": [encode(v, stack | {identity}) for v in value]}
        if type(value) is dict:
            if identity in seen:
                return {"t": "local", "i": seen[identity]}
            i = local(value)
            return {"t": "dict", "i": i, "v": [
                [encode(k, stack | {identity}),
                 encode(v, stack | {identity}, private=k in ("filepath", "source_path"))]
                for k, v in value.items()
            ]}
        return {"t": "local", "i": local(value)}

    def decode(value):
        if not isinstance(value, dict):
            return value
        tag = value["t"]
        if tag in ("local", "enum"):
            return objects[value["i"]]
        if tag == "list":
            obj = objects[value["i"]]
            obj[:] = [decode(item) for item in value["v"]]
            return obj
        if tag == "tuple":
            return tuple(decode(item) for item in value["v"])
        if tag == "dict":
            obj = objects[value["i"]]
            items = [(decode(k), decode(v)) for k, v in value["v"]]
            obj.clear()
            obj.update(items)
            return obj
        if tag == "dataclass":
            obj = objects[value["i"]]
            decoded = {name: decode(item) for name, item in value["v"].items()}
            if obj.__dataclass_params__.frozen:
                return obj
            for name, item in decoded.items():
                setattr(obj, name, item)
            return obj
        raise RuntimeError("WPS_RELAY_RESPONSE_INVALID")

    try:
        model = {"document": encode(document, set())}
        encoded = json.dumps(model, ensure_ascii=False,
                             separators=(",", ":"), allow_nan=False).encode("utf-8")
        compressed = base64.b64encode(gzip.compress(encoded)).decode("ascii")
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise RuntimeError("WPS_RELAY_SERIALIZATION_FAILED") from exc
    payload = {"schema_version": "wps-recognition-relay-v1", "kind": kind,
               "result": {"encoding": "gzip-base64", "content": compressed}}
    result = _relay_payload(api, payload)
    # V1 is an exact echo contract. Compare its fixed string-only envelope,
    # including the complete compressed content, before restoring local objects.
    # Reconstruct the expected envelope rather than trusting a mutated request.
    expected = {"schema_version": "wps-recognition-relay-v1", "kind": kind,
                "result": {"encoding": "gzip-base64", "content": compressed}}
    if type(result) is not dict or type(result.get("result")) is not dict or result != expected:
        raise RuntimeError("WPS_RELAY_RESPONSE_INVALID")
    # The exact echoed bytes have already been verified; decoding them again
    # cannot provide any new evidence. Reuse the original serialized model.
    return decode(model["document"])
