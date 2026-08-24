"""Runtime discovery and loading of built-in paper templates."""

from __future__ import annotations

from pathlib import Path

from .errors import PaperTemplateError
from .core.models import FormatConfig
from .engine.config_loader import load_template_config


TEMPLATE_DIR = Path(__file__).resolve().parent / "resources" / "templates"


def list_templates() -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    for path in sorted(TEMPLATE_DIR.glob("*.json")):
        if path.name.endswith(".schema.json"):
            continue
        try:
            config = load_template_config(path)
        except Exception as exc:
            raise PaperTemplateError("PAPER_TEMPLATE_INVALID") from exc
        result.append(
            {
                "template_id": path.stem,
                "name": config.name,
                "version": config.version,
            }
        )
    if not result:
        raise PaperTemplateError("PAPER_TEMPLATE_NOT_FOUND")
    return result


def load_template(template_id: str) -> FormatConfig:
    if not isinstance(template_id, str) or not template_id.strip():
        raise PaperTemplateError("PAPER_TEMPLATE_REQUIRED")
    template_id = template_id.strip()
    if Path(template_id).name != template_id or Path(template_id).suffix:
        raise PaperTemplateError("PAPER_TEMPLATE_INVALID")
    path = TEMPLATE_DIR / f"{template_id}.json"
    if not path.is_file():
        raise PaperTemplateError("PAPER_TEMPLATE_NOT_FOUND")
    try:
        return load_template_config(path)
    except PaperTemplateError:
        raise
    except Exception as exc:
        raise PaperTemplateError("PAPER_TEMPLATE_INVALID") from exc
