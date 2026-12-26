"""Authorized orchestration for WPS original-document formatting."""
from __future__ import annotations

from collections import Counter
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

from .document_transaction import DocumentTransactionError
from .logging_adapter import NATIVE_LOG_BATCH_LIMIT, log_event
from .native_transport import (
    NATIVE_ROUTE_PREFIX, NativeSnapshot, _SHA256, _snapshot_ref, _validate_host, _verified_document_ref,
    discard_native_snapshot, native_format_test_enabled, register_native_snapshot, snapshot_request,
)


def dispatch_native_format(application, path, body, request_id):
    action = path[len(NATIVE_ROUTE_PREFIX):]
    if action in ("snapshot-start", "snapshot-chunk"):
        return snapshot_request(application, action, body, request_id)
    if action == "prepare":
        try:
            return _prepare(application, body, request_id)
        except Exception as exc:
            application._capture_format_diagnostic(request_id, exc, stage="prepare", source_path="")
            raise
    with application._authorization_lock:
        generation = _validate_host(application, body, request_id, state="executing")
        operation_id = str(body.get("operation_id", ""))
        application._require_apply_operation(request_id, operation_id, command="apply")
        pending = application._authorized_requests[request_id]
        if action in {"packet-start", "packet-chunk", "packet-finish", "packet-abort"}:
            from .native_packet_routes import packet_request
            return packet_request(application, pending, body, request_id, generation, operation_id, action)
        expected = pending["native_structure_expectation"]
        needs_structure = expected.requires_structure
        if action in {"verify-start", "verify-chunk", "verify-finish"}:
            return _verify_page_boxes(application, pending, body, request_id, generation, operation_id, action, expected)
        if action == "start-commit":
            if pending.get("native_application_only") is True:
                raise DocumentTransactionError("WPS_TRANSACTION_INVALID_STATE")
            source_path, identity, revision = _verified_document_ref(body)
            if needs_structure and (
                not pending.get("native_verified_revision") or
                pending["native_verified_revision"] != body.get("proposed_revision")
            ):
                raise DocumentTransactionError("WPS_NATIVE_PLAN_SECTION_STRUCTURE_UNSUPPORTED")
            operation = application.transactions.start_native_commit(
                operation_id, request_id=request_id, generation=generation,
                revision=revision, source_path=source_path, document_identity=identity,
            )
            log_event("INFO", "transaction", "native.commit.started", "原位事务已写入保存前记录", {
                "request_id": request_id, "operation_id_short": operation_id[:12], "stage": "commit",
            })
            return {"state": operation.state}
        if action == "finish":
            if body.get("outcome") != "recovery_required":
                source_path, identity, revision = _verified_document_ref(body)
                operation = application.transactions.get_native(operation_id, request_id)
                if (Path(source_path).resolve(), identity, revision, generation) != (
                    operation.source_path, operation.document_identity, operation.revision, operation.generation,
                ):
                    raise DocumentTransactionError("WPS_NATIVE_DOCUMENT_IDENTITY_INVALID")
            outcome = body.get("outcome")
            retry = body.get("retry_snapshot") is True
            if retry and (outcome != "rolled_back" or pending.get("native_retry_source")):
                raise DocumentTransactionError("WPS_TRANSACTION_INVALID_STATE")
            application_only = outcome == "applied" and pending.get("native_application_only") is True
            if application_only:
                if (body.get("format_verification") != "not_run"
                        or body.get("transaction_integrity_verified") is not True
                        or "verified" in body):
                    raise DocumentTransactionError("WPS_TRANSACTION_INVALID_STATE")
            elif "format_verification" in body or "transaction_integrity_verified" in body:
                raise DocumentTransactionError("WPS_TRANSACTION_INVALID_STATE")
            if outcome == "applied" and (needs_structure or application_only) and (
                not pending.get("native_verified_revision") or
                pending["native_verified_revision"] != body.get("proposed_revision")
            ):
                raise DocumentTransactionError("WPS_NATIVE_PLAN_SECTION_STRUCTURE_UNSUPPORTED")
            packet = application._native_snapshots.get(request_id)
            if getattr(packet, "packet_binding", None) is not None:
                discard_native_snapshot(application, request_id)
            state = application.transactions.finish_native(
                operation_id, request_id=request_id, outcome=body.get("outcome"),
                save_called=body.get("save_called"), verified=body.get("verified") is True,
                **({"format_verification": "not_run", "transaction_integrity_verified": True}
                   if application_only else {}),
            )
            if state == "applied" and pending.get("source") == "ribbon":
                pending["native_applied"] = True
                if application_only:
                    pending["format_verification"] = "not_run"
            pending.pop("preflight_watch", None)
            pending.pop("preflight_sequence", None)
            if retry and state == "rolled_back":
                for key in ("operation_id", "native_structure_expectation", "native_verified_revision", "native_packet_authority",
                             "native_application_only",
                            "native_packet_compiled_rows", "native_packet_compiled_changes"):
                    pending.pop(key, None)
                pending.update(state="authorized", native_retry_source=(operation.source_path, operation.document_identity))
            log_event("INFO" if outcome in ("applied", "committed") else "WARNING", "transaction",
                      "native.finish", "原位事务处理结束", {
                          "request_id": request_id, "operation_id_short": operation_id[:12],
                          "stage": "finalize", "result": body.get("outcome"),
                          **({"format_verification": "not_run", "transaction_integrity_verified": True}
                             if application_only else {}),
                      })
            return {"state": state, **({"format_verification": "not_run", "transaction_integrity_verified": True}
                                       if application_only and state == "applied" else {})}
    raise DocumentTransactionError("WPS_CONTROL_ROUTE_NOT_FOUND")


def _verify_page_boxes(application, pending, body, request_id, generation, operation_id, action, expected):
    from docx import Document

    from .flat_opc import flat_opc_to_docx
    from .native_structure_receipt import NativeTitleBlankProjectionError, verify_native_structure

    operation = application.transactions.get_native(operation_id, request_id)
    source_path, identity, original_revision = _verified_document_ref(body)
    if (Path(source_path).resolve(), generation, identity, original_revision) != (
        operation.source_path, operation.generation, operation.document_identity, operation.revision,
    ):
        raise DocumentTransactionError("WPS_NATIVE_DOCUMENT_IDENTITY_INVALID")
    if operation.state != "prepared" or pending.get("native_verified_revision") or not expected.requires_structure:
        raise DocumentTransactionError("WPS_TRANSACTION_INVALID_STATE")
    if action == "verify-start":
        proposed = body.get("proposed_revision")
        # A repeated attachment check may genuinely have no differences.
        # A new break still cannot pass verify-finish without the true flag.
        if (not isinstance(proposed, str) or not _SHA256.fullmatch(proposed)
                or (expected.page_boxes and proposed == original_revision)):
            raise DocumentTransactionError("WPS_NATIVE_SNAPSHOT_REVISION_MISMATCH")
        packet = application._native_snapshots.get(request_id)
        if getattr(packet, "packet_binding", None) is not None:
            discard_native_snapshot(application, request_id)
        if request_id in application._native_snapshots:
            raise DocumentTransactionError("WPS_NATIVE_SNAPSHOT_ALREADY_STARTED")
        snapshot = NativeSnapshot(request_id, source_path, generation, identity, proposed, operation.source_sha256)
        return register_native_snapshot(application, body, snapshot)
    snapshot = _snapshot_ref(application, body, request_id, generation)
    if action == "verify-chunk":
        snapshot.append(body.get("index"), body.get("text"))
        return {"received_chunks": snapshot.chunk_count}
    try:
        started = monotonic()
        context = {"request_id": request_id, "operation_id_short": operation_id[:12], "stage": "verify_structure",
                   "raw_length": snapshot.byte_count, "chunk_count": snapshot.chunk_count}
        log_event("DEBUG", "format", "native.verify.started", "开始核验 WPS 应用后快照的网格、页脚和受保护部件", context)
        verified_data = snapshot.read_verified(body.get("chunk_count"))
        proposed = Document(BytesIO(flat_opc_to_docx(verified_data)))
        original_bytes = operation.snapshot_path.read_bytes()
        if sha256(original_bytes).hexdigest() != operation.snapshot_sha256:
            raise DocumentTransactionError("WPS_TRANSACTION_RECOVERY_REQUIRED")
        messages = {
            "inline_anchors": "已核对保留段原文、内联标记与继承样式",
            "numbering": "已核对自动编号转换及保留段落",
            "numbering_compaction": "已核验 WPS 移除已转换编号，保留其余编号引用和定义",
            "title_blanks": "正文短标题空段与剩余段落标识已按原排版计划核验",
            "empty_note_separators": "已验证 WPS 新建无引用空分隔符，其他设置仍按原快照核验",
            "source_layout_preserved": "源段落布局属性回读核验通过",
            "decoration_retained": "写后已核对原有装饰仍在原位，模板属性另行核验",
            "decoration_cleared": "写后已核对获准重置的直接装饰已移除",
        }

        def observe(stage, details):
            if stage in {"footer_style_alias", "page_migration"}:
                context.update(details)
            else:
                log_event("DEBUG", "format", "native.verify." + stage, messages[stage], {**context, **details})

        try:
            verify_native_structure(original_bytes, proposed, expected, observe=observe)
        except NativeTitleBlankProjectionError as exc:
            raise DocumentTransactionError(exc.code) from exc
        literal_values = None
        if "packet_literal_rows" in body:
            from .native_font_packets import PacketInputError
            from .native_packet_literal import verify_packet_literals

            authority = pending.get("native_packet_authority")
            compiled = pending.get("native_packet_compiled_rows", set())
            rows = body["packet_literal_rows"]
            if not authority or not isinstance(rows, list) or any(
                not isinstance(row, dict) or type(row.get("source_index")) is not int
                or row["source_index"] not in compiled for row in rows
            ):
                raise DocumentTransactionError("WPS_NATIVE_PACKET_NOT_AUTHORIZED")
            try:
                literal_values = verify_packet_literals(
                    verified_data, rows, authority,
                    literal_font_options=body.get("packet_literal_font_options") is True,
                    effective_build=body.get("packet_effective_build"),
                    packet_changes=pending.get("native_packet_compiled_changes"),
                )
            except (PacketInputError, UnicodeError, RecursionError) as exc:
                raise DocumentTransactionError("WPS_NATIVE_PACKET_INVALID") from exc
        pending["native_verified_revision"] = snapshot.revision
        log_event("INFO", "format", "native.verify.completed", "页脚与受保护部件核验通过，尚未调用保存", {
            **context, "duration_ms": int((monotonic() - started) * 1000),
        })
        return {"verified": True, "revision": snapshot.revision,
                **({"packet_literal_values": literal_values} if literal_values is not None else {})}
    except Exception as exc:
        log_event("ERROR", "format", "native.verify.failed", "应用后快照核验未通过；请核对失败阶段和原包保护项", {
            **context, "duration_ms": int((monotonic() - started) * 1000),
            "error_type": type(exc).__name__, "error_code": getattr(exc, "code", None), **(getattr(exc, "evidence", None) or {}),
        })
        raise
    finally:
        discard_native_snapshot(application, request_id)


def log_cleanup_decisions(decisions, request_id):
    reasons = {
        "eligible": "可安全重置，写入前再核对实际差异",
        "empty": "空段无文字范围",
        "no_direct_format": "没有需要重置的直接格式",
        "protected_range": "范围包含受保护的结构或边界",
        "legacy_writer": "当前写入器不支持带布局核验的重置",
        "preserve_layout": "保留无法完整重建的布局属性，按计划逐项写入",
        "preserve_language_or_hint": "保留校对语言或选字提示，按计划逐项写入字体属性",
    }
    template_reasons = {
        "direction_verified": "已核对本段实际绑定和目标样式的文字方向",
        "metadata_preserved": "保留原有元数据，写后核对原值",
        "decoration_reset": "可按模板清理旧装饰，写后核对实际结果",
        "decoration_preserved": "不重置此范围的旧装饰，按模板逐项覆盖并核对保留值",
    }
    for (kind, reason), count in sorted(decisions.items()):
        label = {"paragraph": "段落", "font": "文字", "mark": "段尾"}[kind]
        event = "native.prepare.template_format" if reason in template_reasons else "native.prepare.cleanup"
        message = template_reasons.get(reason) or reasons[reason]
        log_event("DEBUG", "format", event, label + "旧格式检查，" + message, {
            "request_id": request_id, "stage": "prepare", "property_group": kind, "reason": reason,
            "paragraph_count": count,
        })


def _prepare(application, body, request_id):
    from .flat_opc import flat_opc_to_docx
    from .format_current_document import format_current_document
    from .native_format_plan import NativeFormatPlanError, build_native_format_plan
    from .native_structure_receipt import freeze_native_structure

    snapshot, data, format_config = snapshot_request(application, "prepare", body, request_id)
    host_snapshot = body.get("host_snapshot")
    selected_indexes = body.get("selected_host_paragraph_indexes")
    if not isinstance(host_snapshot, dict) or host_snapshot.get("document_identity") != snapshot.identity:
        raise DocumentTransactionError("WPS_NATIVE_DOCUMENT_IDENTITY_INVALID")
    if selected_indexes is not None and (not isinstance(selected_indexes, list) or not selected_indexes):
        raise DocumentTransactionError("WPS_FORMAT_SCOPE_INVALID")
    prepare_started = monotonic()
    log_event("INFO", "format", "native.prepare.start", "开始转换当前活动文档快照并生成原位排版计划", {
        "request_id": request_id, "stage": "prepare", "raw_length": snapshot.byte_count,
    })
    with TemporaryDirectory(prefix="wps-native-format-") as workspace:
        source = Path(workspace) / "snapshot.docx"
        conversion_started = monotonic()
        packet_source_ids = None
        if body.get("font_packets") is True:
            from .native_font_packets import PacketInputError, source_packet_ids
            try:
                packet_source_ids = source_packet_ids(data)
            except PacketInputError:
                pass  # Optional optimization; continue the existing native planner.
        source.write_bytes(flat_opc_to_docx(data))
        flat_opc_ms = round((monotonic() - conversion_started) * 1000, 1)
        del data
        try:
            engine_started = monotonic()
            runtime = getattr(application, "machine_runtime", None)
            summary_relay = runtime.relay_summary if getattr(runtime, "summary_relay_available", False) is True else None
            formatted = format_current_document(
                str(source), str(Path(workspace) / "formatted.docx"),
                operation_id=uuid4().hex, log_dir=application.log_dir, format_config=format_config,
                host_snapshot=host_snapshot, selected_host_paragraph_indexes=selected_indexes,
                recognition_relay=application.transactions.recognition_relay,
                recognition_summary_relay=summary_relay,
                request_id=request_id, capture_native_provenance=True, strict_source_trial=True,
            )
            engine_ms = round((monotonic() - engine_started) * 1000, 1)
            preservation = []
            decisions = Counter()
            plan_started = monotonic()
            plan = build_native_format_plan(
                source, formatted.output_path, formatted.export_stats, host_snapshot=host_snapshot,
                document_identity=snapshot.identity, host_generation=snapshot.generation,
                document_revision=snapshot.revision, selected_host_paragraph_indexes=selected_indexes,
                enable_verified_page_boxes=selected_indexes is None, enable_native_grid=selected_indexes is None,
                enable_direct_cleanup=body.get("direct_cleanup") is True,
                cleanup_with_layout=body.get("cleanup_with_layout") is True, cleanup_decisions=decisions,
                template_cleanup=body.get("template_cleanup") is True,
                soft_break_format=body.get("soft_break_format") is True,
                normal_language_provenance={"config":format_config,"saved":body.get("normal_language_source_saved") is True,
                    "filename":snapshot.source_path,"digest":snapshot.source_sha256},
                table_format=(format_config or {}).get("table_format"),
                chinese_line_break=(format_config or {}).get("chinese_line_break"),
                preservation_log=preservation,
            )
            native_plan_ms = round((monotonic() - plan_started) * 1000, 1)
            log_event("DEBUG", "format", "native.prepare.plan", "已将排版参考稿转换为原位写入计划", {
                "request_id": request_id, "stage": "prepare", "paragraph_count": len(plan["paragraphs"]),
                "duration_ms": native_plan_ms,
            })
            log_cleanup_decisions(decisions, request_id)
            locale_state = next((item["property_action"] for item in preservation
                                 if item.get("property_origin") == "east_asia_default"), None)
            preservation[:] = [item for item in preservation if item.get("property_origin") != "east_asia_default"]
            if locale_state:
                log_event("WARNING" if locale_state.startswith("unconfirmed_") else "DEBUG", "format",
                          "native.prepare.default_language", "已核对东亚排版语言的来源及处理方式",
                          {"request_id": request_id, "stage": "prepare", "property_action": locale_state})
            structure_expectation = freeze_native_structure(plan, preservation_records=preservation)
            packet_authority = None
            if packet_source_ids is not None:
                from .native_font_packets import freeze_authority
                packet_authority = freeze_authority(plan, packet_source_ids)
            retained = structure_expectation.retained_rows
            if retained:
                log_event("WARNING", "format", "native.prepare.inline_anchors",
                          "已定位只读保留段落，将核对原段及继承样式，继续排版其他段落", {
                              "request_id": request_id, "stage": "prepare",
                              "paragraph_count": len(retained), "source_index": retained[0],
                          })
            if plan.get("numbering"):
                lists = plan["numbering"]
                log_event("INFO", "format", "native.prepare.numbering", "已绑定完整自动编号组，保留未获转换授权的段落", {
                    "request_id": request_id, "stage": "prepare", "block_count": len(lists["groups"]),
                    "paragraph_count": len(lists["held"]),
                })
            if preservation:
                log_event("INFO", "format", "native.prepare.body_objects_preserved",
                          "正文标记、图形或复杂表格将留在原位，继续排可编辑段落；写后核对原对象及位置", {
                              "request_id": request_id, "stage": "prepare",
                              "block_count": len(preservation), **preservation[0],
                          })
                for item in preservation:
                    if item.get("property_action") == "preserve_leading_empty":
                        log_event("INFO", "format", "native.prepare.leading_empty_preserved",
                                  "首个空段占两个宿主位置，后续正文已定位，保留空段并在写后复核", {
                                      "request_id": request_id, "stage": "prepare", **item,
                                  })
                    if item.get("property_action") == "preserve_bookmark_paragraph":
                        log_event("INFO", "format", "native.prepare.bookmark_preserved",
                                  "保留含书签的原段落，继续排可编辑段落；写后核验书签和原段落", {
                                      "request_id": request_id, "stage": "prepare", **item,
                                  })
            if any(box.get("wps_number_in_dash") for box in plan.get("page_boxes", ())):
                log_event("INFO", "format", "native.prepare.wps_page_migration",
                          "已识别 WPS 旧式纯页码，计划按模板重建动态页码", {
                              "request_id": request_id, "stage": "prepare", "source_footer_count": 1,
                              "target_footer_count": len(plan["page_boxes"]),
                          })
            elif any("replaces" in box for box in plan.get("page_boxes", ())):
                log_event("INFO", "format", "native.prepare.owned_page_refresh",
                          "已核对插件页码标记和字段，按当前设置原位重建页码，不替换页脚", {
                              "request_id": request_id, "stage": "prepare",
                              "source_footer_count": len(plan["page_boxes"]),
                          })
        except NativeFormatPlanError as exc:
            evidence = exc.evidence or {}
            if evidence.get("property_origin") == "host_snapshot":
                event, message = "native.prepare.host_snapshot_unbound", "WPS 宿主段落范围与文档快照无法对应"
            elif evidence.get("property_origin") == "body_topology":
                event = "native.prepare.body_structure_changed"
                message = "原文和排版参考稿的块位置或内容不一致；请核对首个差异块、相邻类型及前后数量"
            elif exc.code == "WPS_NATIVE_PLAN_GRID_HEIGHT_CONFLICT":
                event = "native.prepare.grid_height_conflict"
                message = "每页行数与网格行距的乘积超过可用版心高度（所需/可用值以 twip 计）"
            elif exc.code == "WPS_NATIVE_PLAN_GRID_PITCH_UNSUPPORTED":
                event = "native.prepare.section_grid_unverified"
                message = "WPS 页网格的字符或行距变更尚不能等价写入"
            elif "section_index" in evidence:
                event, message = "native.prepare.section_changed", "排版结果改变了原位适配器不能写入的分节结构；请核对变化节点和页脚数量"
            elif evidence.get("property_action") == "verify_protected_paragraph":
                event = "native.prepare.property_unsupported"
                message = "受保护段落与排版参考稿不一致；请核对段落序号以及原段和参考稿的对象类型"
            elif "property_name" in evidence or "host_paragraph_index" in evidence:
                event, message = "native.prepare.property_unsupported", "排版计划不能等价处理一项格式；请核对段落序号、属性来源和属性名称"
            else:
                event, message = "native.prepare.rejected", "准备阶段未能生成有效原位计划；请核对文档映射或输出结构"
            log_event("ERROR", "format", event, message + "，未修改文档", {
                "request_id": request_id, "stage": "prepare", "error_code": exc.code, **evidence,
                "duration_ms": round((monotonic() - prepare_started) * 1000, 1),
            })
            raise
        transaction_started = monotonic()
        with application._authorization_lock:
            _validate_host(application, body, request_id, state="starting")
            application_only_requested = (body.get("format_verification") == "not_run"
                                          and application._authorized_requests[request_id].get("source") == "ribbon"
                                          and structure_expectation.requires_structure
                                          and not native_format_test_enabled())
            operation = application.transactions.prepare_native(
                snapshot.source_path, request_id=request_id, generation=snapshot.generation,
                revision=snapshot.revision, snapshot_path=source, document_identity=snapshot.identity,
                expected_source_sha256=snapshot.source_sha256,
                live_only=application._authorized_requests[request_id].get("source") == "ribbon",
                **({"allow_application_only": True} if application_only_requested else {}),
            )
            try:
                application._bind_apply_operation(request_id, operation.operation_id)
                application._authorized_requests[request_id]["native_in_place"] = True
                application._authorized_requests[request_id]["native_structure_expectation"] = structure_expectation
                if getattr(operation, "application_only_allowed", False):
                    application._authorized_requests[request_id]["native_application_only"] = True
                if packet_authority:
                    application._authorized_requests[request_id]["native_packet_authority"] = packet_authority
            except Exception:
                application.transactions.finish_native(
                    operation.operation_id, request_id=request_id,
                    outcome="rolled_back", save_called=False, verified=True,
                )
                raise
        transaction_ms = round((monotonic() - transaction_started) * 1000, 1)
    log_event("INFO", "format", "native.prepare.completed", "原位排版计划及事务快照已准备", {
        "request_id": request_id, "stage": "prepare", "operation_id_short": operation.operation_id[:12],
        "duration_ms": round((monotonic() - prepare_started) * 1000, 1),
        "flat_opc_ms": flat_opc_ms, "engine_ms": engine_ms, "native_plan_ms": native_plan_ms,
        "transaction_ms": transaction_ms,
        "paragraph_count": formatted.paragraph_count, "table_count": len(plan.get("tables", ())),
    })
    return {
        "operation_id": operation.operation_id, "state": operation.state, "plan": plan,
        **({"format_verification": "not_run"} if getattr(operation, "application_only_allowed", False) else {}),
        **({"font_packets": True, "font_packet_rows": sorted(packet_authority)} if packet_authority else {}),
        "native_log_batch_limit": NATIVE_LOG_BATCH_LIMIT,
        "planned_paragraph_count": len(plan["paragraphs"]),
        "east_asia_language_state": locale_state,
        "preserved_page_geometry": any(item.get("property_action") == "preserve_page_geometry" for item in preservation),
        "preserved_inline_count": sum(
            item.get("property_action") == "preserve_inline_anchor"
            or (item.get("expected_part") == "line_break" and item.get("property_action") == "preserve_manual_break")
            for item in preservation
        ),
        "preserved_numbering_count": sum(
            item.get("property_action") == "preserve_native_list"
            and (selected_indexes is None or item.get("host_paragraph_index") in selected_indexes)
            for item in preservation
        ),
        "paragraph_count": formatted.paragraph_count, "heading_count": formatted.heading_count,
        "body_count": formatted.body_count, "log_file": formatted.log_path.name,
    }
