"""Test-only factory for old file journals; never imported by the WPS application."""

from __future__ import annotations

from typing import Optional

from apps.wps.control.format_current_document import format_current_document


def prepare_historical_replacement(
    self,
    source_path: str,
    format_config = None,
    *,
    request_id: str = "",
    host_snapshot: Optional[dict] = None,
    selected_host_paragraph_indexes: Optional[list[int]] = None,
):
    def render(source_file, target_file, operation_id, scope_arguments):
        return format_current_document(
            str(source_file),
            str(target_file),
            operation_id=operation_id,
            log_dir=self.log_dir,
            format_config=format_config,
            request_id=request_id,
            recognition_relay=self.recognition_relay,
            **scope_arguments,
        )

    return self._prepare_document(
        source_path,
        render,
        command="apply",
        request_id=request_id,
        host_snapshot=host_snapshot,
        selected_host_paragraph_indexes=selected_host_paragraph_indexes,
    )
