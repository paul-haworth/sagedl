"""Filename rendering and sanitisation for downloaded documents."""

from __future__ import annotations

import re
from pathlib import Path

from .errors import NamingError

# Characters that are problematic on Windows, macOS, and Linux.
_INVALID_CHARS = re.compile(r'[\x00-\x1f\x7f<>:"/\\|?*]')
_WHITESPACE = re.compile(r"\s+")


def format_period(value: object) -> str:
    """Format a Sage RptPeriode (YYYYMM / int) as YYYY-MM."""
    if value is None or value == "":
        return "unknown-period"
    try:
        n = int(value)  # also handles numeric strings
    except (TypeError, ValueError):
        return sanitize_component(str(value)) or "unknown-period"
    if n <= 0:
        return "unknown-period"
    year, month = divmod(n, 100)
    if month < 1 or month > 12 or year < 1000:
        return str(value)
    return f"{year:04d}-{month:02d}"


def format_date(created_on: object) -> str:
    """Extract YYYY-MM-DD from an ISO timestamp such as 2026-12-16T13:01:43.827."""
    if not created_on:
        return "unknown-date"
    text = str(created_on).strip()
    date_part = text.split("T", 1)[0].split(" ", 1)[0]
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_part):
        return date_part
    return sanitize_component(text) or "unknown-date"


def sanitize_component(value: str) -> str:
    """Make a metadata field safe for use as part of a filename."""
    value = _INVALID_CHARS.sub("_", value)
    value = _WHITESPACE.sub("_", value.strip())
    value = value.strip("._")
    return value


def render_filename(template: str, document: dict) -> str:
    """Render the configured filename template for a document metadata dict."""
    doc_type = sanitize_component(str(document.get("Name") or "document")) or "document"
    fields = {
        "period": format_period(document.get("RptPeriode")),
        "date": format_date(document.get("CreatedOn")),
        "type": doc_type,
        "title": doc_type,
        "id": str(document.get("ID", "")),
        "ko_period": format_period(document.get("KoPeriode")),
        "template_id": str(document.get("TemplateID", "")),
    }
    try:
        rendered = template.format_map(fields)
    except KeyError as exc:
        raise NamingError(
            f"filename template {template!r} uses unknown placeholder {exc}"
        ) from exc
    except (ValueError, IndexError) as exc:
        raise NamingError(f"invalid filename template {template!r}: {exc}") from exc

    # The rendered path may contain sub-directories separated by "/" (or "\"),
    # but must stay relative to output_dir and each component must be safe.
    rendered = rendered.replace("\\", "/")
    parts = rendered.split("/")
    clean_parts: list[str] = []
    for part in parts:
        clean = sanitize_component(part)
        if not clean or clean in (".", ".."):
            raise NamingError(
                f"filename template {template!r} produced an empty or unsafe path component"
            )
        clean_parts.append(clean)
    return "/".join(clean_parts)


def unique_path(directory: Path, filename: str) -> Path:
    """Return a non-existing path in directory, appending -2, -3, ... if needed.

    filename may be a relative path containing sub-directories.
    """
    relative = Path(filename)
    target_dir = directory / relative.parent if relative.parent != Path(".") else directory
    candidate = target_dir / relative.name
    if not candidate.exists():
        return candidate
    stem = relative.stem
    suffix = relative.suffix
    counter = 2
    while True:
        candidate = target_dir / f"{stem}-{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1
