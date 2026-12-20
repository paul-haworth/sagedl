"""Command line interface for sagedl."""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from pathlib import Path

from . import __version__, auth
from .capture import parse_har
from .client import SageClient
from .config import (
    config_path,
    load_config,
    manifest_path,
    save_config,
    session_path,
)
from .errors import SageError
from .renaming import rename_existing
from .store import Manifest
from .sync import run_sync


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sagedl",
        description="Download documents from the Sage HR employee portal with proper filenames.",
    )
    parser.add_argument("--version", action="version", version=f"sagedl {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_import = sub.add_parser(
        "import-har",
        help="read base URL, browser User-Agent and Cloudflare cookies from a HAR file",
    )
    p_import.add_argument("har", type=Path, help="path to the HAR file saved from Firefox")
    p_import.set_defaults(func=cmd_import_har)

    p_login = sub.add_parser(
        "login", help="store credentials in the OS keyring and obtain a Sage session"
    )
    p_login.add_argument("--username", help="Sage username (defaults to configured username)")
    p_login.set_defaults(func=cmd_login)

    p_list = sub.add_parser("list", help="list documents on the portal and their local status")
    p_list.add_argument("--json", action="store_true", help="print raw JSON document metadata")
    p_list.set_defaults(func=cmd_list)

    p_sync = sub.add_parser(
        "sync", help="download documents that are not in the local manifest yet"
    )
    p_sync.add_argument(
        "--dry-run", action="store_true", help="show what would be downloaded without saving"
    )
    p_sync.add_argument(
        "--since",
        help="only consider documents from this period onwards (YYYY-MM, YYYYMM or YYYY)",
    )
    p_sync.add_argument("--out", type=Path, help="override the configured output directory")
    p_sync.set_defaults(func=cmd_sync)

    p_rename = sub.add_parser(
        "rename-files",
        help="rename already-downloaded files to match the current filename template",
    )
    p_rename.add_argument(
        "--dry-run", action="store_true", help="show planned renames without renaming"
    )
    p_rename.add_argument("--out", type=Path, help="override the configured output directory")
    p_rename.set_defaults(func=cmd_rename_files)

    p_reset = sub.add_parser(
        "reset",
        help="reset download state in the manifest so documents are downloaded again",
    )
    target = p_reset.add_mutually_exclusive_group(required=True)
    target.add_argument("--all", dest="all_docs", action="store_true", help="reset every document")
    target.add_argument(
        "--id",
        dest="ids",
        action="append",
        type=int,
        help="reset a specific document ID (repeatable)",
    )
    p_reset.add_argument("--yes", "-y", action="store_true", help="skip confirmation prompt")
    p_reset.add_argument(
        "--delete-files",
        action="store_true",
        help="also delete the corresponding local files from the output directory",
    )
    p_reset.add_argument("--dry-run", action="store_true", help="show what would be reset")
    p_reset.add_argument("--out", type=Path, help="output directory used with --delete-files")
    p_reset.set_defaults(func=cmd_reset)

    return parser


def cmd_import_har(args: argparse.Namespace) -> int:
    info = parse_har(args.har)
    cfg = load_config()
    cfg.base_url = info.base_url
    if info.user_agent:
        cfg.cloudflare_user_agent = info.user_agent
    if info.cf_clearance:
        cfg.cf_clearance = info.cf_clearance
    if info.cf_bm:
        cfg.cf_bm = info.cf_bm
    if info.username:
        cfg.username = info.username
    save_config(cfg)
    print(f"Imported {info.entry_count} HAR entries into {config_path()}")
    print(f"Base URL: {cfg.base_url}")
    print(f"Browser User-Agent: {'captured' if cfg.cloudflare_user_agent else 'not found'}")
    print(f"Cloudflare cf_clearance: {'captured' if cfg.cf_clearance else 'not found'}")
    if info.username:
        print(f"Username: {info.username}")
    else:
        print("Username: not found")
    if info.password:
        if not cfg.username:
            print(
                "Password: found in HAR, but no username; not stored in OS keyring",
                file=sys.stderr,
            )
        else:
            try:
                auth.store_password(cfg, cfg.username, info.password)
            except SageError as exc:
                print(
                    f"Password: found in HAR, but could not store in OS keyring: {exc}",
                    file=sys.stderr,
                )
            else:
                print("Password: found in HAR and stored in OS keyring")
    elif info.password_redacted:
        print(
            "Password: redacted in HAR; run 'sagedl login --username "
            f"{cfg.username or '<username>'}' to enter it"
        )
    else:
        print("Password: not found in HAR; run 'sagedl login' to enter it")
    return 0


def cmd_login(args: argparse.Namespace) -> int:
    cfg = load_config()
    cfg.require_base_url()
    username = args.username or cfg.username
    if not username:
        try:
            username = input("Sage username: ").strip()
        except EOFError:
            raise SageError("no username provided") from None
    if not username:
        raise SageError("no username provided")

    password = getpass.getpass("Sage password: ")
    if not password:
        raise SageError("no password provided")

    cfg.username = username
    client = SageClient(cfg)
    # Authenticate before persisting the password so a typo is not saved.
    auth.perform_login(client.http, cfg, username, password)
    auth.save_session(client.http, session_path())
    auth.store_password(cfg, username, password)
    save_config(cfg)
    print(f"Login successful for {username}; session saved to {session_path()}")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    cfg = load_config()
    client = SageClient(cfg)
    sp = session_path()
    client.ensure_authenticated(sp)
    md_nr, an_nr = client.call_with_relogin(sp, client.employee_key)
    docs = client.call_with_relogin(sp, lambda: client.list_documents(md_nr, an_nr))

    if args.json:
        print(json.dumps(docs, indent=2, ensure_ascii=False))
        return 0

    manifest = Manifest(manifest_path())
    try:
        from .naming import format_date, format_period, render_filename

        rows = []
        for doc in sorted(docs, key=lambda d: int(d.get("ID") or 0)):
            status = "downloaded" if manifest.is_downloaded(int(doc["ID"])) else "NEW"
            if not doc.get("Released") or doc.get("ToBeDeleted"):
                status = "ignored"
            rows.append(
                (
                    str(doc.get("ID", "")),
                    format_period(doc.get("RptPeriode")),
                    format_date(doc.get("CreatedOn")),
                    render_filename(cfg.filename_template, doc),
                    status,
                )
            )
        widths = [
            max(len(head), *(len(r[i]) for r in rows)) if rows else len(head)
            for i, head in enumerate(("ID", "PERIOD", "DATE", "FILENAME", "STATUS"))
        ]
        header = ("ID", "PERIOD", "DATE", "FILENAME", "STATUS")
        print("  ".join(h.ljust(widths[i]) for i, h in enumerate(header)))
        for row in rows:
            print("  ".join(row[i].ljust(widths[i]) for i in range(len(row))))
        new_count = sum(1 for r in rows if r[4] == "NEW")
        if new_count:
            print(f"\n{new_count} new document(s) not yet downloaded.")
    finally:
        manifest.close()
    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    cfg = load_config()
    client = SageClient(cfg)
    sp = session_path()
    client.ensure_authenticated(sp)

    manifest = Manifest(manifest_path())
    try:
        result = run_sync(
            cfg,
            client,
            manifest,
            sp,
            dry_run=args.dry_run,
            since=args.since,
            output_dir=args.out.expanduser() if args.out else None,
        )
    finally:
        manifest.close()

    if not args.dry_run:
        # Persist any refreshed session expiry from this run.
        try:
            auth.save_session(client.http, sp)
        except OSError:
            pass

    if args.dry_run:
        for entry in result.would_download:
            print(f"would download {entry}")
        print(
            f"Dry run: {len(result.would_download)} to download, "
            f"{result.already_downloaded} already downloaded, "
            f"{result.skipped_filtered} ignored/filtered."
        )
    else:
        for entry in result.downloaded:
            print(f"downloaded {entry}")
        print(
            f"Sync complete: {len(result.downloaded)} downloaded, "
            f"{result.already_downloaded} already downloaded, "
            f"{result.skipped_filtered} ignored/filtered."
        )
    for err in result.errors:
        print(f"error: {err}", file=sys.stderr)
    return 1 if result.errors else 0


def cmd_rename_files(args: argparse.Namespace) -> int:
    cfg = load_config()
    # Persist the migrated template if a config file already exists (for
    # example one that still contains the date in the template).
    if config_path().exists():
        save_config(cfg)

    manifest = Manifest(manifest_path())
    try:
        result = rename_existing(
            cfg,
            manifest,
            dry_run=args.dry_run,
            output_dir=args.out.expanduser() if args.out else None,
        )
    finally:
        manifest.close()

    prefix = "would rename " if args.dry_run else "renamed "
    for old, new in result.renamed:
        print(f"{prefix}{old} -> {new}")
    for missing in result.missing:
        print(f"missing file: {missing}", file=sys.stderr)
    for err in result.errors:
        print(f"error: {err}", file=sys.stderr)

    mode = "Dry run" if args.dry_run else "Rename complete"
    print(
        f"{mode}: {len(result.renamed)} renamed, "
        f"{result.already_correct} already correct, "
        f"{len(result.missing)} missing."
    )
    return 1 if result.errors else 0


def cmd_reset(args: argparse.Namespace) -> int:
    cfg = load_config()
    mpath = manifest_path()
    if not mpath.exists():
        print("Manifest does not exist; nothing to reset.")
        return 0

    manifest = Manifest(mpath)
    try:
        if args.all_docs:
            records = manifest.all()
            requested_ids = None
        else:
            ids = list(dict.fromkeys(args.ids or []))
            requested_ids = ids
            records = [rec for rec in (manifest.get(i) for i in ids) if rec is not None]
            unknown = [i for i in ids if manifest.get(i) is None]
            for doc_id in unknown:
                print(f"warning: document ID {doc_id} is not in the manifest", file=sys.stderr)
        if not records:
            print("No matching downloaded state to reset.")
            return 0

        out_dir = (args.out.expanduser() if args.out else cfg.output_path()).resolve()
        files_to_delete: list[Path] = []
        if args.delete_files:
            for rec in records:
                candidate = (out_dir / rec.filename).resolve()
                if out_dir in candidate.parents and candidate.exists():
                    files_to_delete.append(candidate)

        for rec in records:
            print(f"  {rec.doc_id}: {rec.filename}")
        action = "delete state and %d file(s)" % len(files_to_delete) if args.delete_files else "delete state"
        if args.dry_run:
            print(
                f"Dry run: would {action} for {len(records)} document(s); "
                f"{len(files_to_delete)} local file(s) exist."
            )
            return 0

        if not args.yes:
            prompt = f"Reset download state for {len(records)} document(s)"
            if args.delete_files:
                prompt += f" and delete {len(files_to_delete)} local file(s)"
            prompt += "? [y/N] "
            try:
                answer = input(prompt).strip().lower()
            except EOFError:
                print("aborted; pass --yes to confirm", file=sys.stderr)
                return 1
            if answer not in ("y", "yes"):
                print("aborted")
                return 0

        errors: list[str] = []
        deleted = 0
        for path in files_to_delete:
            try:
                path.unlink()
                deleted += 1
            except OSError as exc:
                errors.append(f"could not delete {path}: {exc}")

        removed = manifest.reset(requested_ids)
        print(
            f"Reset download state for {len(removed)} document(s)"
            + (f"; deleted {deleted} local file(s)." if args.delete_files else ".")
        )
        if not args.delete_files:
            print(
                "Local files were kept. A future sync will download these documents "
                "again (with -2 suffixes if the files still exist); use --delete-files "
                "to remove them as well."
            )
        for err in errors:
            print(f"error: {err}", file=sys.stderr)
        return 1 if errors else 0
    finally:
        manifest.close()


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except SageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
