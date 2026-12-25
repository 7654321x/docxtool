"""Official processing modes. Only the transport decides how to handle conflicts."""

from __future__ import annotations

from docxtool.document.errors import ConfigValidationError


DEFAULT_PROCESSING_STRATEGY = "structural"


def normalize_processing_strategy(value: str) -> str:
    """Canonicalize an explicit setting; no input default is inferred here."""
    if not isinstance(value, str):
        raise ConfigValidationError("processing.mode", "必须是字符串")
    mode = value.strip().lower()
    if mode == "smart":
        return DEFAULT_PROCESSING_STRATEGY
    if mode in {"structural", "strict", "normalize"}:
        return mode
    raise ConfigValidationError(
        "processing.mode", "仅支持 smart、strict、normalize 或 structural",
    )
