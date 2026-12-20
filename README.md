# sagedl

Downloads documents from the Sage HR employee portal with
proper filenames, only fetching documents that are new since the last run.

It uses plain HTTP requests (`httpx`) — no browser automation. It logs in itself
using your Sage username/password (stored in the OS keyring) and keeps a local SQLite
manifest of already-downloaded documents.

## How the portal works (from the HAR capture)

- **Login** is a plain ASP.NET form (no SSO, MFA disabled):
  1. `GET /mportal/Login.aspx` → session/cookie + `__VIEWSTATE`, `__EVENTVALIDATION`, …
  2. `POST /hrportalapi//Authorization` → sets `SageHRWebApi_SessionKey`
  3. `POST /hrportalapi//Security/Calculate` → sets sliding expiry `SageHRWebApi_Expiration`
  4. `POST /mportal/Login.aspx` (form username/password) → portal session
- **Who am I:** `GET /hrportalapi/AuthorizationInfo` → `EmployeeKey.MdNr` / `AnNr`.
- **Document list:** `GET /hrportalapi/Employee/Pay/Documents?MdNr=…&AnNr=…&sbc=false`
  returns JSON with `ID`, `RptPeriode` (YYYYMM), `Name` (type), `CreatedOn`, `Released`,
  `ToBeDeleted`, …
- **Preview** (not used by sagedl): `GET /hrportalapi/Employee/Pay/DocumentPreview?id=…`
  and `…&pageIndex=N` (JPEG pages).
- **Download** is a plain `GET` that the site opens in a new tab:
  `GET /hrportalapi/Employee/Pay/Documents?id=<ID>&inline=false`
  (the server always sends the generic `Document.pdf`, hence the renaming problem).
- **Cloudflare** fronts the portal. If it challenges Python requests, sagedl sends the
  `cf_clearance` (and `__cf_bm`) cookies plus the browser User-Agent captured from a HAR.

## Installation

```bash
cd /home/paul/workspace/repos/sagedl
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

`pyproject.toml` uses the `hatchling` build backend (`hatch build`, `hatch shell`),
and Hatch's default environment is configured to use the same `.venv` directory
in the repo (`[tool.hatch.envs.default] path = ".venv"`), so `hatch shell` reuses it:

```bash
hatch shell          # uses .venv in the repo directory
sagedl --help
```

Or run without installing:

```bash
PYTHONPATH=src python3 -m sagedl.cli --help
```

Dependencies: `httpx`, `keyring` (plus `pytest` for development).

## First-time setup

1. Import portal URL, browser User-Agent and Cloudflare cookies from a HAR file
   (the one in `har-records/` works; keep HAR files private — they contain session
   cookies and personal data, which is why `har-records/` and `*.har` are gitignored):

   ```bash
   sagedl import-har "har-records/portal130028743.bpo-sage.de_Archive [26-12-19 17-31-35].har"
   ```

2. Store credentials in the OS keyring and verify the login flow:

   ```bash
   sagedl login --username paha6339
   ```

   `sagedl import-har` also extracts the Sage username and password from the
   login POST / `Authorization` request body when they are present and not
   redacted. The username is written to `config.toml`; the password is stored
   in the OS keyring automatically (never printed, never written to config). If
   the HAR password was replaced with `*****`, `import-har` says so and you
   still need `sagedl login` once. After credentials are imported/logged in,
   `sagedl sync` logs in automatically.

3. Check the document list (optional):

   ```bash
   sagedl list
   sagedl list --json
   ```

4. Download all not-yet-seen documents (first run fetches the existing 91):

   ```bash
   sagedl sync --dry-run    # preview what will be downloaded
   sagedl sync
   ```

Files are saved to `~/Downloads/SageDocuments` by default, named from the metadata:

```
{period}_{type}.pdf   →   2026-12_Lohnscheine.pdf
                          2026-06_Entgeltnachweis_SV.pdf
```

`RptPeriode` is formatted as `YYYY-MM`, and spaces in `Name` become `_`. The
creation date is not part of the default filename. Change `filename_template`
(tokens available: `{period}`, `{date}`, `{type}`, `{title}`, `{id}`,
`{ko_period}`, `{template_id}`) and `output_dir` in
`~/.config/sagedl/config.toml` if you want something else.

#### Sub-directories by document type

The template can contain `/` sub-directories. For example, put each type in its
own folder:

```toml
filename_template = "{type}/{period}_{type}.pdf"
```

This produces e.g.:

```
~/Downloads/SageDocuments/Lohnscheine/2026-12_Lohnscheine.pdf
~/Downloads/SageDocuments/Entgeltnachweis_SV/2026-06_Entgeltnachweis_SV.pdf
```

Sub-directories are created automatically on download and by
`sagedl rename-files`, which moves existing files into the configured layout.
Path traversal (`..`) and absolute paths are rejected; each path segment is
sanitised like a normal filename.

### Renaming files downloaded with the old date-in-name template

Earlier versions saved files as `{period}-{date}_{type}.pdf`. To migrate existing
downloads and update the manifest:

```bash
sagedl rename-files --dry-run   # preview old -> new names
sagedl rename-files
```

Any legacy `filename_template` in `config.toml` is migrated to the new default
automatically (`{period}-{date}_{type}.pdf` → `{period}_{type}.pdf`).

### Resetting download state

The manifest tracks which document IDs have already been downloaded. To make
documents eligible for download again:

```bash
sagedl reset --all --dry-run          # show what would be reset
sagedl reset --all                    # reset all document IDs (asks to confirm)
sagedl reset --all --yes              # non-interactive
sagedl reset --id 183331              # reset one document ID (repeatable)
sagedl reset --all --delete-files     # also remove the local files
```

By default local files are kept, so a subsequent `sagedl sync` downloads the
documents again with `-2` suffixes if files with the same name still exist.
Use `--delete-files` when you want a clean re-download.

## Daily use

```bash
sagedl sync
```

- Logs in again automatically when the session is missing, expired, or rejected (401).
- Compares document `ID`s against `~/.local/share/sagedl/manifest.db` (SQLite) and
  downloads only unseen, released, non-deleted documents.
- Downloads to `.part`, verifies the response starts with `%PDF`, then renames atomically.
- Skips existing local filenames by appending `-2`, `-3`, …
- Useful flags: `--dry-run`, `--since 2026-12` (or `YYYYMM` / `YYYY`), `--out DIR`.

Suggested cron entry (runs daily at 08:00):

```cron
0 8 * * * sagedl sync >> ~/.local/state/sagedl.log 2>&1
```

## Files

| Path | Purpose |
| --- | --- |
| `~/.config/sagedl/config.toml` | portal URL, username, output dir, filename template, Cloudflare cookies (mode 600) |
| `~/.config/sagedl/session.json` | Sage session cookies (mode 600) |
| `~/.local/share/sagedl/manifest.db` | SQLite manifest of downloaded document IDs/hashes |
| OS keyring (`service: sagedl`) | Sage password, key `<host>:<username>` |

`SAGEDL_CONFIG_DIR` and `SAGEDL_DATA_DIR` override the config/data directories.

## Notes and troubleshooting

- **Cloudflare 403/challenge:** refresh `cf_clearance` by saving a new HAR from Firefox
  (DevTools → Network → gear → Persist Logs → log in → Documents → Save All As HAR) and
  running `sagedl import-har <file.har>` again. The cookie is tied to your IP and browser
  User-Agent.
- **MFA:** the captured account does not use MFA. If MFA is enabled later, pure-HTTP login
  will fail with an explicit error.
- **Expired session:** `SageHRWebApi_Expiration` is ~20 minutes and slides with activity;
  sagedl re-logs in transparently when needed.
- **Testing:** `PYTHONPATH=src python3 -m unittest discover -s tests -v` or `pytest`.
