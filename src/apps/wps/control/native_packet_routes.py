"""Bounded, operation-owned transport for optional mark-free font packets."""
from __future__ import annotations

import json
import math
from pathlib import Path

from .document_transaction import DocumentTransactionError
from .native_font_packets import PacketInputError, compile_packets, sha_text
from .native_transport import (
    NativeSnapshot, _SHA256, _snapshot_ref, _verified_document_ref,
    discard_native_snapshot, register_native_snapshot,
)


def _pairs(pairs):
    values = {}
    for key, value in pairs:
        if key in values:
            raise PacketInputError("WPS_NATIVE_PACKET_INVALID")
        values[key] = value
    return values


def _constant(_):
    raise PacketInputError("WPS_NATIVE_PACKET_INVALID")


def _integer(token):
    if len(token) > 20:
        raise PacketInputError("WPS_NATIVE_PACKET_INVALID")
    return int(token)


def _decimal(token):
    if len(token) > 64:
        raise PacketInputError("WPS_NATIVE_PACKET_INVALID")
    value = float(token)
    if not math.isfinite(value):
        raise PacketInputError("WPS_NATIVE_PACKET_INVALID")
    return value


def _decode(data):
    try:
        envelope = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_constant,
                              parse_int=_integer, parse_float=_decimal)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise DocumentTransactionError("WPS_NATIVE_PACKET_INVALID") from exc
    if (not isinstance(envelope, dict) or set(envelope) != {"snapshot_xml", "template_xml", "rows"}
            or not isinstance(envelope["snapshot_xml"], str) or not isinstance(envelope["template_xml"], str)):
        raise DocumentTransactionError("WPS_NATIVE_PACKET_INVALID")
    return envelope


def _record_changes(pending, rows, fragments):
    """Conservative union of every successful compile's direct-font changes.

    An abandoned/recompiled packet may add intervals here, never subtract
    them. This can only reduce inherited-preserved proof coverage.
    """
    succeeded = {fragment["index"] for fragment in fragments if "xml" in fragment}
    changes = pending.setdefault("native_packet_compiled_changes", {})
    for row in rows:
        index = row["source_index"]
        if index not in succeeded:
            continue
        ranges = changes.setdefault(index, {})
        added = {}
        for span in row["spans"]:
            for key in span["change"]:
                added.setdefault(key, []).append((span["start"], span["end"]))
        for key, intervals in added.items():
            merged = []
            for start, end in sorted((*ranges.get(key, ()), *intervals)):
                if merged and start <= merged[-1][1]:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], end))
                else:
                    merged.append((start, end))
            ranges[key] = tuple(merged)

def packet_request(application, pending, body, request_id, generation, operation_id, action):
    """Called inside the same native authorization lock as verify/finish."""
    authority = pending.get("native_packet_authority")
    if not authority or pending.get("native_verified_revision"):
        raise DocumentTransactionError("WPS_NATIVE_PACKET_NOT_AUTHORIZED")
    operation = application.transactions.get_native(operation_id, request_id)
    if operation.state != "prepared":
        raise DocumentTransactionError("WPS_TRANSACTION_INVALID_STATE")
    snapshot = None if action == "packet-start" else _snapshot_ref(
        application, body, request_id, generation, packet=True,
    )
    try:
        source_path, identity, revision = _verified_document_ref(body)
        if (Path(source_path).resolve(), generation, identity, revision) != (
            operation.source_path, operation.generation, operation.document_identity, operation.revision,
        ):
            raise DocumentTransactionError("WPS_NATIVE_DOCUMENT_IDENTITY_INVALID")
        stage = body.get("stage")
        stage_revision = body.get("stage_revision")
        if (stage not in ("body_base", "headings") or not isinstance(stage_revision, str)
                or not _SHA256.fullmatch(stage_revision)):
            raise DocumentTransactionError("WPS_NATIVE_PACKET_INVALID")
        binding = (operation_id, stage, stage_revision, revision, identity)
        if action == "packet-start":
            envelope_revision = body.get("envelope_revision")
            if not isinstance(envelope_revision, str) or not _SHA256.fullmatch(envelope_revision):
                raise DocumentTransactionError("WPS_NATIVE_PACKET_INVALID")
            if request_id in application._native_snapshots:
                raise DocumentTransactionError("WPS_NATIVE_SNAPSHOT_ALREADY_STARTED")
            created = NativeSnapshot(request_id, source_path, generation, identity,
                                     envelope_revision, operation.source_sha256)
            created.packet_binding = binding
            return register_native_snapshot(application, body, created)
        if snapshot.packet_binding != binding or body.get("envelope_revision") != snapshot.revision:
            raise DocumentTransactionError("WPS_NATIVE_PACKET_BINDING_MISMATCH")
        if action == "packet-abort":
            discard_native_snapshot(application, request_id)
            return {"discarded": True}
        if action == "packet-chunk":
            snapshot.append(body.get("index"), body.get("text"))
            return {"received_chunks": snapshot.chunk_count}
        if action != "packet-finish":
            raise DocumentTransactionError("WPS_CONTROL_ROUTE_NOT_FOUND")
        envelope = _decode(snapshot.read_verified(body.get("chunk_count")))
        try:
            actual_revision = sha_text(envelope["snapshot_xml"])
        except UnicodeError as exc:
            raise DocumentTransactionError("WPS_NATIVE_PACKET_INVALID") from exc
        if actual_revision != stage_revision:
            raise DocumentTransactionError("WPS_NATIVE_PACKET_REVISION_MISMATCH")
        try:
            fragments = compile_packets(envelope["snapshot_xml"], envelope["template_xml"],
                                       envelope["rows"], authority, stage)
        except (PacketInputError, UnicodeError, RecursionError) as exc:
            raise DocumentTransactionError("WPS_NATIVE_PACKET_INVALID") from exc
        pending.setdefault("native_packet_compiled_rows", set()).update(
            fragment["index"] for fragment in fragments if "xml" in fragment
        )
        _record_changes(pending, envelope["rows"], fragments)
        return {"stage": stage, "stage_revision": stage_revision, "envelope_revision": snapshot.revision,
                "fragments": fragments}
    except BaseException:
        # Authorized owner and correct stream token were established above.
        # Never leave a failed packet spool blocking a later native verify.
        if snapshot is not None:
            discard_native_snapshot(application, request_id)
        raise
    finally:
        if action == "packet-finish":
            discard_native_snapshot(application, request_id)