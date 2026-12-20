"""Synchronisation logic: diff the Sage document list against the local manifest."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path

from .client import SageClient
from .config import Config, ConfigError
from .errors import AuthError, CloudflareError, SessionExpired
from .naming import render_filename, unique_path
from .store import Manifest


@dataclass
class SyncResult:
    total_documents: int = 0
    already_downloaded: int = 0
    downloaded: list[str] = field(default_factory=list)
    would_download: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    skipped_filtered: int = 0


def _eligible(doc: dict) -> bool:
    return bool(doc.get("Released")) and not bool(doc.get("ToBeDeleted"))


def _doc_int(doc: dict, key: str) -> int | None:
    val = doc.get(key)
    if val is None or val == "":
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _parse_since(value: str | None) -> int | None:
    """Parse --since values like 2026-03, 202603, or 2026 into YYYYMM minimum."""
    if not value:
        return None
    cleaned = value.strip()
    if "-" in cleaned:
        parts = cleaned.split("-")
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            year, month = int(parts[0]), int(parts[1])
            if 1 <= month <= 12 and year >= 1000:
                return year * 100 + month
    if cleaned.isdigit():
        n = int(cleaned)
        if len(cleaned) == 4:  # YYYY
            return n * 100 + 1
        if len(cleaned) == 6:  # YYYYMM
            year, month = divmod(n, 100)
            if 1 <= month <= 12 and year >= 1000:
                return n
    raise ConfigError(
        f"invalid --since value {value!r}; use YYYY-MM, YYYYMM, or YYYY"
    )


def _write_atomic(directory: Path, target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    with open(part, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(part, target)


def run_sync(
    config: Config,
    client: SageClient,
    manifest: Manifest,
    session_file: Path,
    *,
    dry_run: bool = False,
    since: str | None = None,
    output_dir: Path | None = None,
) -> SyncResult:
    result = SyncResult()
    minimum_period = _parse_since(since)
    out_dir = Path(output_dir) if output_dir else config.output_path()
    if not dry_run:
        out_dir.mkdir(parents=True, exist_ok=True)

    # Session should already be valid, but a stale cookie jar can still expire
    # between runs; the relogin wrapper handles that for every API call.
    docs = client.call_with_relogin(
        session_file,
        lambda: client.list_documents(*client.employee_key()),
    )
    result.total_documents = len(docs)

    for doc in sorted(docs, key=lambda d: int(d.get("ID") or 0)):
        if not _eligible(doc):
            result.skipped_filtered += 1
            continue
        period = _doc_int(doc, "RptPeriode")
        if minimum_period is not None and (period is None or period < minimum_period):
            result.skipped_filtered += 1
            continue
        try:
            doc_id = int(doc["ID"])
        except (KeyError, TypeError, ValueError):
            result.errors.append(f"document without usable ID: {doc!r}")
            continue

        if manifest.is_downloaded(doc_id):
            result.already_downloaded += 1
            continue

        try:
            filename = render_filename(config.filename_template, doc)
        except Exception as exc:
            result.errors.append(f"document {doc_id}: {exc}")
            continue

        if dry_run:
            result.would_download.append(f"{doc_id}: {filename}")
            continue

        try:
            content = client.call_with_relogin(
                session_file, lambda: client.download_document(doc_id)
            )
        except (CloudflareError, AuthError, SessionExpired):
            # Systemic authentication failure: abort instead of retrying for
            # every remaining document.
            raise
        except Exception as exc:
            result.errors.append(f"document {doc_id}: {exc}")
            continue

        target = unique_path(out_dir, filename)
        try:
            _write_atomic(out_dir, target, content)
        except OSError as exc:
            result.errors.append(f"document {doc_id}: could not write file: {exc}")
            continue

        digest = hashlib.sha256(content).hexdigest()
        relative_name = target.relative_to(out_dir).as_posix()
        manifest.record(
            doc_id=doc_id,
            title=str(doc.get("Name") or ""),
            period=period,
            created_on=str(doc.get("CreatedOn") or ""),
            filename=relative_name,
            sha256=digest,
            size=len(content),
        )
        result.downloaded.append(f"{doc_id}: {relative_name}")

    return result
