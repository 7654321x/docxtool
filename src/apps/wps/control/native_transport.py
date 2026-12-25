"""Bounded loopback transport for the active WordOpenXML snapshot.

Only the authorized, current host can spool data. Chunks never reach logs or
the recognition relay. Each authorized request owns one bounded stream, closed on
consumption, terminal state, or host replacement.
"""
from __future__ import annotations

import hashlib
import os
import re
import sys
from pathlib import Path
from tempfile import TemporaryFile
from uuid import uuid4

from .transactions.models import DocumentTransactionError, sha256_file
from .transactions.native import NATIVE_DOCUMENT_SUFFIXES, native_document_identity

PREVIEW_SNAPSHOT_ROUTES = frozenset(("/v1/recognize/snapshot-start", "/v1/recognize/snapshot-chunk"))
NATIVE_ROUTE_PREFIX = "/v1/format/native/"
NATIVE_ROUTES = frozenset(NATIVE_ROUTE_PREFIX + action for action in (
    "snapshot-start", "snapshot-chunk", "prepare", "verify-start", "verify-chunk", "verify-finish",
    "start-commit", "finish", "packet-start", "packet-chunk", "packet-finish", "packet-abort",
))
_MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024
_MAX_CHUNK_BYTES = 2 * 1024 * 1024
_SHA256 = re.compile(r"[a-f0-9]{64}")


def native_format_test_enabled():
    return not getattr(sys, "frozen", False) and os.environ.get("DOCXTOOL_WPS_NATIVE_IN_PLACE_TEST") == "1"


def native_page_box_trial_path():
    raw = os.environ.get("DOCXTOOL_WPS_NATIVE_PAGE_BOX_TEST_FILE")
    if not native_format_test_enabled() or not raw or not Path(raw).is_absolute():
        return None
    return Path(raw).resolve()


def native_snapshot_trial_identity():
    path = native_page_box_trial_path()
    if path is not None and os.environ.get("DOCXTOOL_WPS_NATIVE_MARGIN_TRIAL") == "1":
        return native_document_identity(path)
    return None


class NativeSnapshot:
    def __init__(self, request_id, source_path, generation, identity, revision, source_sha256):
        self.request_id = request_id
        self.source_path = source_path
        self.generation = generation
        self.identity = identity
        self.revision = revision
        self.source_sha256 = source_sha256
        self.token = uuid4().hex
        self.chunk_count = 0
        self.byte_count = 0
        self.digest = hashlib.sha256()
        self.stream = TemporaryFile(mode="w+b")

    def append(self, index, text):
        if type(index) is not int or index != self.chunk_count or not isinstance(text, str) or not text:
            raise DocumentTransactionError("WPS_NATIVE_SNAPSHOT_CHUNK_INVALID")
        if len(text) > _MAX_CHUNK_BYTES:
            raise DocumentTransactionError("WPS_NATIVE_SNAPSHOT_TOO_LARGE")
        try:
            payload = text.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise DocumentTransactionError("WPS_NATIVE_SNAPSHOT_CHUNK_INVALID") from exc
        if len(payload) > _MAX_CHUNK_BYTES or self.byte_count + len(payload) > _MAX_SNAPSHOT_BYTES:
            raise DocumentTransactionError("WPS_NATIVE_SNAPSHOT_TOO_LARGE")
        self.stream.write(payload)
        self.chunk_count += 1
        self.byte_count += len(payload)
        self.digest.update(payload)

    def read_verified(self, chunk_count):
        if type(chunk_count) is not int or chunk_count != self.chunk_count or not self.byte_count:
            raise DocumentTransactionError("WPS_NATIVE_SNAPSHOT_INCOMPLETE")
        if self.digest.hexdigest() != self.revision:
            raise DocumentTransactionError("WPS_NATIVE_SNAPSHOT_REVISION_MISMATCH")
        self.stream.seek(0)
        return self.stream.read()

    def close(self):
        self.stream.close()


def register_native_snapshot(application, body, snapshot):
    """Accept an optional first chunk under the caller's authorization lock."""
    try:
        reply = {"snapshot_id": snapshot.token}
        if "first_chunk" in body:
            snapshot.append(0, body["first_chunk"])
            reply["received_chunks"] = snapshot.chunk_count
        application._native_snapshots[snapshot.request_id] = snapshot
        return reply
    except BaseException:
        snapshot.close()
        raise


def discard_native_snapshot(application, request_id):
    snapshot = application._native_snapshots.pop(request_id, None)
    if snapshot is not None:
        snapshot.close()


def _validate_host(application, body, request_id, *, state):
    generation = body.get("host_generation")
    if type(generation) is not int or generation < 1:
        raise DocumentTransactionError("WPS_HOST_GENERATION_INVALID")
    application.host_bridge.validate_host(body.get("host_context_id"), generation)
    pending = application._authorized_requests.get(request_id)
    if (pending is None or pending.get("command") != "apply"
            or pending.get("host_generation") != generation or pending.get("state") != state):
        raise DocumentTransactionError("WPS_APPLY_AUTHORIZATION_REQUIRED")
    return generation


def _snapshot_ref(application, body, request_id, generation, *, packet=False):
    snapshot = application._native_snapshots.get(request_id)
    if (snapshot is None or snapshot.request_id != request_id or snapshot.generation != generation
            or snapshot.token != body.get("snapshot_id")
            or (getattr(snapshot, "packet_binding", None) is not None) != packet):
        raise DocumentTransactionError("WPS_NATIVE_SNAPSHOT_NOT_FOUND")
    return snapshot


def _verified_document_ref(body):
    path = body.get("source_path")
    identity = body.get("document_identity")
    revision = body.get("document_revision")
    if (not isinstance(path, str) or not 1 <= len(path) <= 4096
            or not path.lower().endswith(NATIVE_DOCUMENT_SUFFIXES) or any(ord(c) < 32 for c in path)
            or not isinstance(identity, str) or not _SHA256.fullmatch(identity)
            or not isinstance(revision, str) or not _SHA256.fullmatch(revision)):
        raise DocumentTransactionError("WPS_NATIVE_DOCUMENT_IDENTITY_INVALID")
    expected = native_document_identity(path)
    if identity != expected:
        raise DocumentTransactionError("WPS_NATIVE_DOCUMENT_IDENTITY_INVALID")
    return path, identity, revision


def preview_snapshot_request(application, action, body, request_id):
    """Reuse the bounded spool without acquiring a formatting grant or opening a transaction."""
    with application._authorization_lock:
        generation = body.get("host_generation")
        expected = application.host_bridge.preview_document_hash(body.get("host_context_id"), generation, request_id)
        if action == "snapshot-start":
            identity, revision = body.get("document_identity"), body.get("document_revision")
            if (not isinstance(identity, str) or not _SHA256.fullmatch(identity)
                    or not isinstance(revision, str) or not _SHA256.fullmatch(revision)
                    or (expected and expected != identity)):
                raise DocumentTransactionError("WPS_NATIVE_DOCUMENT_IDENTITY_INVALID")
            if request_id in application._native_snapshots:
                raise DocumentTransactionError("WPS_NATIVE_SNAPSHOT_ALREADY_STARTED")
            snapshot = NativeSnapshot(request_id, "", generation, identity, revision, "")
            application._native_snapshots[request_id] = snapshot
            return {"snapshot_id": snapshot.token}
        snapshot = _snapshot_ref(application, body, request_id, generation)
        if action == "snapshot-chunk":
            snapshot.append(body.get("index"), body.get("text"))
            return {"received_chunks": snapshot.chunk_count}
        try:
            return snapshot.read_verified(body.get("chunk_count"))
        finally:
            discard_native_snapshot(application, request_id)


def snapshot_request(application, action, body, request_id):
    with application._authorization_lock:
        generation = _validate_host(application, body, request_id, state="authorized")
        if action == "snapshot-start":
            path, identity, revision = _verified_document_ref(body)
            retry_source = application._authorized_requests[request_id].get("native_retry_source")
            pending = application._authorized_requests[request_id]
            if pending.get("source") != "ribbon" and application.transactions.recovery_required_error:
                raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_REQUIRED")
            if retry_source and (Path(path).resolve(), identity) != retry_source:
                raise DocumentTransactionError("WPS_NATIVE_DOCUMENT_IDENTITY_INVALID")
            if request_id in application._native_snapshots:
                raise DocumentTransactionError("WPS_NATIVE_SNAPSHOT_ALREADY_STARTED")
            source = Path(path)
            if not source.is_absolute() or not source.is_file():
                raise DocumentTransactionError("INVALID_DOCX_INPUT")
            if pending.get("source") == "ribbon":
                application.transactions.check_live_available(source.resolve(), request_id)
            try:
                source_sha256 = sha256_file(source)
            except OSError as exc:
                raise DocumentTransactionError("WPS_TRANSACTION_SOURCE_HASH_FAILED") from exc
            snapshot = NativeSnapshot(request_id, path, generation, identity, revision, source_sha256)
            return register_native_snapshot(application, body, snapshot)
        snapshot = _snapshot_ref(application, body, request_id, generation)
        if action == "snapshot-chunk":
            snapshot.append(body.get("index"), body.get("text"))
            return {"received_chunks": snapshot.chunk_count}
        try:
            data = snapshot.read_verified(body.get("chunk_count"))
            format_config = application._claim_apply_authorization(request_id)
            return snapshot, data, format_config
        finally:
            discard_native_snapshot(application, request_id)
