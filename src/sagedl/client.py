"""HTTP client for the Sage HR portal API."""

from __future__ import annotations

import time
from pathlib import Path
from urllib.parse import urlparse

import httpx

from . import auth
from .config import Config
from .errors import ApiError, AuthError, CloudflareError, SessionExpired

_FIREFOX_UA = (
    "Mozilla/5.0 (X11; Linux x86_64; rv:161.0) Gecko/20100101 Firefox/161.0"
)
_JSON_ACCEPT = "application/json, text/javascript, */*; q=0.01"


def _looks_like_cloudflare(resp: httpx.Response) -> bool:
    if resp.headers.get("cf-mitigated", "").lower() == "challenge":
        return True
    if resp.status_code not in (403, 429, 503):
        return False
    body = resp.text[:5000].lower() if resp.content else ""
    return any(
        marker in body
        for marker in ("just a moment", "cf-chl", "challenge-platform", "cloudflare")
    )


class SageClient:
    def __init__(self, config: Config, *, http_client: httpx.Client | None = None):
        self.config = config
        self.base_url = config.require_base_url()
        self.host = urlparse(self.base_url).netloc
        self.headers = {
            "User-Agent": config.cloudflare_user_agent or _FIREFOX_UA,
            "Accept-Language": "en-US,en;q=0.9",
        }
        self.http = http_client or httpx.Client(
            follow_redirects=True,
            timeout=httpx.Timeout(30.0, read=180.0),
        )
        self.http.headers.update(self.headers)
        self.apply_cloudflare_cookies()

    # -- cookies / auth ----------------------------------------------------

    def _cookie_value(self, name: str) -> str:
        try:
            return self.http.cookies.get(name) or ""
        except Exception:
            return ""

    def apply_cloudflare_cookies(self) -> None:
        if self.config.cf_clearance:
            self.http.cookies.set(
                "cf_clearance", self.config.cf_clearance, domain=self.host, path="/"
            )
        if self.config.cf_bm:
            self.http.cookies.set(
                "__cf_bm", self.config.cf_bm, domain=self.host, path="/"
            )

    def session_has_time_left(self) -> bool:
        if not self._cookie_value("SageHRWebApi_SessionKey"):
            return False
        raw_exp = self._cookie_value("SageHRWebApi_Expiration")
        if not raw_exp:
            return True
        try:
            expires_ms = int(raw_exp)
        except ValueError:
            return True
        return expires_ms > time.time() * 1000 + 30_000

    def ensure_authenticated(self, session_file: Path, *, force: bool = False) -> None:
        """Load a usable session or log in again (using keyring credentials)."""
        if not force:
            if auth.load_session(self.http, session_file, self.host):
                self.apply_cloudflare_cookies()
                if self.session_has_time_left():
                    return

        username = self.config.username
        if not username:
            raise AuthError(
                "no username configured. Run 'sagedl login --username <name>' first."
            )
        password = auth.lookup_password(self.config)
        if not password:
            raise AuthError(
                "no stored password for this account. "
                "Run 'sagedl login' to store it in the OS keyring."
            )
        auth.perform_login(self.http, self.config, username, password)
        self.apply_cloudflare_cookies()
        auth.save_session(self.http, session_file)

    def call_with_relogin(self, session_file: Path, func):
        """Call func(); on an expired session log in again and retry once."""
        try:
            return func()
        except SessionExpired:
            self.ensure_authenticated(session_file, force=True)
            return func()

    # -- API requests ------------------------------------------------------

    def _api_headers(self) -> dict[str, str]:
        return {
            **self.headers,
            "Accept": _JSON_ACCEPT,
            "Content-Type": "application/json; charset=utf-8",
            "Cache-Control": "no-cache",
            "SageHR-Culture": "en-GB",
            "Origin": self.base_url,
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
        }

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        headers = self._api_headers()
        headers.update(kwargs.pop("headers", {}))
        try:
            resp = self.http.request(
                method, self.base_url + path, headers=headers, **kwargs
            )
        except httpx.HTTPError as exc:
            raise ApiError(f"request to {path} failed: {exc}") from exc

        if _looks_like_cloudflare(resp):
            raise CloudflareError(
                "Cloudflare challenged the API request. Refresh your cf_clearance "
                "cookie by saving a fresh HAR from the browser and running "
                "'sagedl import-har <file.har>'."
            )
        if resp.status_code in (401, 419) or 300 <= resp.status_code < 400:
            raise SessionExpired(f"session rejected (HTTP {resp.status_code})")
        if resp.status_code >= 400:
            snippet = resp.text[:200].replace("\n", " ").strip()
            raise ApiError(f"API returned HTTP {resp.status_code}: {snippet}")
        return resp

    def _get_json(self, path: str, params: dict | None = None):
        resp = self._request("GET", path, params=params)
        ctype = resp.headers.get("content-type", "").lower()
        if "json" not in ctype:
            snippet = resp.text[:120].replace("\n", " ").strip()
            if "<html" in snippet.lower() or "login" in snippet.lower():
                raise SessionExpired("API returned the login page instead of JSON")
            raise ApiError(
                f"expected JSON from {path}, got content-type {ctype!r}: {snippet}"
            )
        try:
            return resp.json()
        except ValueError as exc:
            raise ApiError(f"invalid JSON from {path}: {exc}") from exc

    # -- endpoints ---------------------------------------------------------

    def authorization_info(self) -> dict:
        data = self._get_json("/hrportalapi/AuthorizationInfo")
        if not isinstance(data, dict):
            raise ApiError("unexpected AuthorizationInfo response")
        return data

    def employee_key(self) -> tuple[int, int]:
        info = self.authorization_info()
        key = info.get("EmployeeKey") or {}
        try:
            return int(key["MdNr"]), int(key["AnNr"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ApiError(
                "could not determine the employee key from AuthorizationInfo"
            ) from exc

    def list_documents(self, md_nr: int, an_nr: int) -> list[dict]:
        data = self._get_json(
            "/hrportalapi/Employee/Pay/Documents",
            params={
                "MdNr": md_nr,
                "AnNr": an_nr,
                "sbc": "false",
                "_": str(int(time.time() * 1000)),
            },
        )
        if not isinstance(data, list):
            raise ApiError("unexpected document list response")
        return data

    def download_document(self, doc_id: int) -> bytes:
        resp = self._request(
            "GET",
            "/hrportalapi/Employee/Pay/Documents",
            params={"id": doc_id, "inline": "false"},
        )
        content = resp.content
        if not content.startswith(b"%PDF"):
            ctype = resp.headers.get("content-type", "").lower()
            if "html" in ctype or b"<html" in content[:500].lower():
                raise SessionExpired(
                    "download returned the login page instead of a PDF"
                )
            raise ApiError(
                f"download for document {doc_id} did not return a PDF "
                f"(content-type {ctype!r}, {len(content)} bytes)"
            )
        return content
