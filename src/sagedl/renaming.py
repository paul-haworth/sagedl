"""Rename already-downloaded files to match the current filename template."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config
from .naming import render_filename, unique_path
from .store import Manifest


@dataclass
class RenameResult:
    renamed: list[tuple[str, str]] = field(default_factory=list)
    already_correct: int = 0
    missing: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _relative_name(directory: Path, path: Path) -> str:
    return path.relative_to(directory).as_posix()


def _choose_target(directory: Path, filename: str, reserved: set[str]) -> Path:
    candidate = unique_path(directory, filename)
    if _relative_name(directory, candidate) not in reserved:
        return candidate
    relative = Path(filename)
    target_dir = directory / relative.parent if relative.parent != Path(".") else directory
    stem = relative.stem
    suffix = relative.suffix
    counter = 2
    while True:
        name = f"{stem}-{counter}{suffix}"
        candidate = target_dir / name
        if (
            not candidate.exists()
            and _relative_name(directory, candidate) not in reserved
        ):
            return candidate
        counter += 1


def rename_existing(
    config: Config,
    manifest: Manifest,
    *,
    dry_run: bool = False,
    output_dir: Path | None = None,
) -> RenameResult:
    result = RenameResult()
    out_dir = Path(output_dir) if output_dir else config.output_path()
    reserved: set[str] = set()

    for record in manifest.all():
        doc = {
            "ID": record.doc_id,
            "RptPeriode": record.period,
            "Name": record.title,
            "CreatedOn": record.created_on,
        }
        try:
            desired = render_filename(config.filename_template, doc)
        except Exception as exc:
            result.errors.append(f"document {record.doc_id}: {exc}")
            continue

        old_path = out_dir / record.filename
        if not old_path.exists():
            result.missing.append(record.filename)
            continue
        old_relative = Path(record.filename).as_posix()
        if old_relative == desired:
            result.already_correct += 1
            reserved.add(desired)
            continue

        target = _choose_target(out_dir, desired, reserved)
        target_relative = _relative_name(out_dir, target)
        reserved.add(target_relative)
        if dry_run:
            result.renamed.append((old_relative, target_relative))
            continue

        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(old_path, target)
        except OSError as exc:
            result.errors.append(
                f"document {record.doc_id}: could not rename {old_relative}: {exc}"
            )
            continue

        manifest.update_filename(record.doc_id, target_relative)
        result.renamed.append((old_relative, target_relative))

    return result
