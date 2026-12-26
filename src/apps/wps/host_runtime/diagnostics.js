(function () {
  "use strict";
  // The allowlist belongs to the logging capability, never to the WPS host.
  const SAFE_DETAIL_FIELDS = new Set([
    "application_available", "applied_count", "applied_total", "batch_index", "binding_status", "block_count", "bootstrap_id", "node_count",
    "block_index", "blocks", "busy", "command", "compatibility_warnings", "confirmed_count",
    "config_present", "control_port", "control_url_present", "docxtool_version", "duration_ms", "error_code", "error_type", "flushed_count",
    "headings", "heading_level", "host_instance_id_short", "host_paragraph_index", "http_status", "interval_ms", "method",
    "operation_id_short", "pane_instance_id_present", "paragraph_count", "paragraphs", "path", "plan_id_short",
    "plugin_storage_available", "poll_interval_ms", "raw_length", "raw_present", "chunk_count", "reason", "previous_request_id", "request_id", "request_key", "response_ok", "review", "review_count",
    "stage", "checkpoint", "document_saved", "recovery_copy_saved", "start_utf16", "end_utf16", "status_bar_visible", "table_paragraph_count", "token_present", "queued_count",
    "characters_count", "first_ordinal", "end_ordinal", "first_boundary_present", "last_boundary_present", "set_range_available",
    "capture_rows_ms", "capture_xml_ms", "snapshot_upload_ms", "prepare_ms", "host_apply_ms",
    "structure_verify_ms", "commit_ms", "presentation_ms", "packet_compile_ms",
    "packet_count", "packet_changed_property_count", "packet_eligible_count", "writer_version", "wps_build",
    "format_verification", "transaction_integrity_verified",
    "command_font_count", "command_paragraph_count", "command_binding_count", "retained_original_validation_obligations_count",
    "rollback_snapshot_only_property_count", "rollback_command_fields_verification",
    "rollback_undo_count", "rollback_single_undo_confirmed", "rollback_grid_verification", "rollback_snapshot_receipt_verified", "rollback_snapshot_receipt_accepted",
    "rollback_retained_property_readback_matches", "rollback_retained_standard_property_readback_matches",
    "total_duration_ms", "type_id", "unresolved", "unresolved_count", "validated_count", "skipped_count", "skipped_blank_count",
    "failed_count", "wait_attempts", "request_status",
    "deleted_count", "document_id_short", "event_sequence", "log_file", "pending_present", "slot_occupied",
    "callbacks_registered", "state", "host_ready", "cleared_count", "cause_event",
    "primary_error_code", "previous_status", "current_status", "preview_confirmed_count",
    "preview_eligible_count", "preview_review_count", "bound_count", "body_node_count", "body_bound_count",
    "body_unresolved_count", "warning_code", "raw_utf16_length", "normalized_utf16_length",
    "reference_span_count", "note_reference_paragraph_count", "note_reference_bound_count",
    "note_reference_unresolved_count", "footnote_reference_count", "endnote_reference_count",
    "conversion_state", "inline_shape_count", "mismatch_count", "section_count",
    "shape_count", "source_format", "target_format", "target_state",
    "bridge_ready", "command_sequence", "generation_changed", "host_generation",
    "replaced", "state_revision", "wait_timed_out", "page_version", "pane_branch",
    "pane_dock_position", "pane_expected_dock_position", "pane_found", "pane_id",
    "pane_visible", "pane_width", "active_document_present", "active_window_present",
    "document_matches_expected", "observed_delay_ms", "pane_reference_matches",
    "pane_dock_position_before", "pane_dock_position_requested", "pane_dock_position_after",
    "pane_dock_position_effective", "pane_width_before", "pane_width_requested",
    "pane_width_after", "pane_width_effective", "pane_visible_before", "pane_visible_requested",
    "pane_visible_after", "pane_visible_effective", "stored_pane_id_present",
    "scope_mode", "selected_count", "page_count", "separator_style", "separator_color_verified",
    "signer_present", "toc_title_count", "toc1_count", "toc2_count", "toc3_count",
    "toc_page_number_count", "format_failed_count", "collection_read_failure_count", "range_read_failure_count",
    "toc_present", "contract_available", "toc_result_located", "formatted_entry_count", "unrecognized_entry_count", "complete",
    "source", "style_key", "lookup_mode", "builtin_id", "lookup_success", "builtin_confirmed", "style_name_kind",
    "style_index", "style_count", "change_count", "matched_style_count", "hidden_style_count", "failed_style_count", "gallery_warning_count", "profile_style_count",
    "reference_matches", "target_identity_readable", "active_identity_readable",
    "line_spacing_pt", "document_read_only", "failure_reason", "field_name", "expected_value", "observed_value",
    "expected_font", "observed_font", "expected_size_pt", "observed_size_pt", "expected_bold", "observed_bold",
    "expected_color_index", "observed_color_index",
    "unit", "observed_indent_pt",
    "scanned_paragraph_count", "matched_paragraph_count", "migrated_paragraph_count",
    "expected_alignment", "observed_alignment", "readback_ok", "rollback_count", "rollback_failed",
    "host_phase", "property_group", "property_name", "property_action", "actual_state", "actual_value",
    "rollback_attempted", "rollback_setter_failed", "rollback_property_readback_matches",
    "rollback_snapshot_matches", "rollback_saved_matches",
    "rollback_saved_state_stable", "rollback_standard_property_readback_matches",
    "rollback_drawing_grid_readback_matches", "rollback_text_grid_readback_matches",
    "rollback_drawing_grid_failed_property", "rollback_text_grid_failed_property",
    "property_origin", "source_index", "output_index", "run_start_utf16", "section_index",
    "table_count", "table_index", "row_index", "cell_index", "paragraph_index",
    "expected_length", "actual_length", "range_start_matches", "range_end_matches", "observed_count",
    "planned_property_count", "write_attempted", "save_called", "ownership_lost",
    "font_range_count", "font_property_op_count", "font_write_count", "paragraph_batch_count",
    "animation_unit", "batch_kind", "grapheme_index", "grapheme_count", "grapheme_range_count", "grapheme_range_start", "grapheme_range_end",
    "grapheme_start_utf16", "grapheme_end_utf16", "grapheme_utf16_length", "grapheme_source_run_count",
    "grapheme_property_op_count", "planned_grapheme_range_count", "grapheme_batch_count",
    "changed_grapheme_batch_count", "unchanged_grapheme_batch_count", "grapheme_refresh_count",
    "changed_grapheme_count", "grapheme_write_count", "paragraph_duration_ms", "yield_method", "last_refresh_state",
    "write_mode", "property_op_count", "refresh_count", "refresh_attempt_count", "refresh_trace_count", "setup_batch_count",
    "write_duration_ms", "refresh_duration_ms", "snapshot_before_ms", "snapshot_after_ms",
    "snapshot_duration_ms", "safety_check_ms", "host_check_performed", "host_check_count", "host_check_ms",
    "snapshot_read_count", "snapshot_mode", "readback_duration_ms",
    "xml_readback_property_count", "native_readback_property_count", "xml_readback_disagreement_count",
    "xml_color_readback_property_count", "xml_underline_readback_property_count", "xml_font_slot_readback_property_count",
    "xml_paragraph_readback_property_count",
    "native_batch_proven_property_count", "native_batch_getter_count", "native_batch_range_count",
    "merged_write_count", "merged_target_count",
    "eligible_count", "unchanged_count", "protected_count", "unavailable_count",
    "host_check_interval", "host_check_policy", "yield_mode",
    "event_loop_yield_ms", "total_yield_ms", "property_range_start", "property_range_end",
    "expected_part", "observed_part", "offset_utf16"
  ]);

  function safeDetails(details) {
    const result = {};
    if (!details || typeof details !== "object") return result;
    Object.keys(details).slice(0, 64).forEach((key) => {
      const value = details[key];
      if (key === "heading_level" && (!Number.isInteger(value) || value < 0 || value > 4)) return;
      if (SAFE_DETAIL_FIELDS.has(key) && (["string", "number", "boolean"].includes(typeof value) || value == null)) {
        result[key] = typeof value === "string" ? value.replace(/[\r\n\t]/g, " ").slice(0, 64) : value;
      }
    });
    return result;
  }

  window.DocxToolHostDiagnostics = Object.freeze({ safeDetails });
})();
