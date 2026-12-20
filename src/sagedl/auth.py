"""Sage HR HTTP login flow, keyring credential storage, and session persistence."""

from __future__ import annotations

import json
import os
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

from .config import Config
from .errors import AuthError, CloudflareError

KEYRING_SERVICE = "sagedl"

_USERNAME_FIELD = "ctl00$cphContent$txtUsername"
_PASSWORD_FIELD = "ctl00$cphContent$txtPassword"
_LOGIN_BUTTON_FIELD = "ctl00$cphContent$cmdLogin"
_MFA_FIELD = "ctl00$cphContent$txtMultiFactor"

_HTML_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
_JSON_ACCEPT = "application/json, text/javascript, */*; q=0.01"


class _FormParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.inputs: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "input":
            return
        attr = {k.lower(): (v or "") for k, v in attrs}
        name = attr.get("name")
        if not name:
            return
        input_type = attr.get("type", "text").lower()
        if input_type in {"submit", "button", "image", "reset"}:
            return
        if input_type == "checkbox" and "checked" not in attr:
            return
        self.inputs[name] = attr.get("value", "")


def parse_hidden_inputs(html: str) -> dict[str, str]:
    parser = _FormParser()
    parser.feed(html)
    return parser.inputs


def _is_cloudflare_challenge(resp: httpx.Response) -> bool:
    if resp.headers.get("cf-mitigated", "").lower() == "challenge":
        return True
    if resp.status_code not in (403, 429, 503):
        return False
    body = resp.text.lower() if resp.content else ""
    return any(
        marker in body
        for marker in ("just a moment", "cf-chl", "challenge-platform", "cloudflare")
    )


def _check_response(resp: httpx.Response, step: str) -> None:
    if _is_cloudflare_challenge(resp):
        raise CloudflareError(
            f"Cloudflare challenged the {step} request (HTTP {resp.status_code}). "
            "Refresh your cf_clearance cookie with 'sagedl import-har <fresh.har>'."
        )


def _cookie(client: httpx.Client, name: str) -> str:
    try:
        return client.cookies.get(name) or ""
    except Exception:
        return ""


def perform_login(
    client: httpx.Client,
    config: Config,
    username: str,
    password: str,
) -> None:
    """Execute the same HTTP login sequence as the portal login page."""
    base = config.require_base_url()
    if not username or not password:
        raise AuthError("username and password are required for login")
    if config.cloudflare_user_agent:
        client.headers["User-Agent"] = config.cloudflare_user_agent

    # Clear any stale Sage session cookies, keeping Cloudflare clearance cookies.
    for cookie in list(client.cookies.jar):
        if cookie.name not in ("cf_clearance", "__cf_bm"):
            client.cookies.delete(cookie.name, domain=cookie.domain, path=cookie.path)

    # 1. Load the login page for ASP.NET WebForms hidden fields + DB key cookie.
    login_url = f"{base}/mportal/Login.aspx"
    resp = client.get(
        login_url,
        headers={
            "Accept": _HTML_ACCEPT,
            "Upgrade-Insecure-Requests": "1",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Sec-Fetch-User": "?1",
        },
    )
    _check_response(resp, "login page")
    if resp.status_code >= 400:
        raise AuthError(f"login page returned HTTP {resp.status_code}")

    fields = parse_hidden_inputs(resp.text)
    if "__VIEWSTATE" not in fields:
        raise AuthError(
            "login page did not contain the expected ASP.NET form; "
            "the portal layout may have changed"
        )

    db_key = _cookie(client, "SageHR-WebApiDatabaseConnection")
    if not db_key:
        raise AuthError(
            "login page did not set SageHR-WebApiDatabaseConnection; "
            "the portal layout may have changed"
        )

    api_headers = {
        "Accept": _JSON_ACCEPT,
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "no-cache",
        "SageHR-Culture": "en-GB",
        "SageHR-WebApiDatabaseConnection": db_key,
        "Origin": base,
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
    }

    # 2. API credential pre-check, which creates the API session cookie.
    payload = {"Username": username, "Password": password, "NtAuthorization": False}
    resp = client.post(
        f"{base}/hrportalapi//Authorization",
        content=json.dumps(payload),
        headers=api_headers,
    )
    _check_response(resp, "authorization")
    if resp.status_code not in (200, 204):
        detail = resp.text.strip().replace("\n", " ")[:200]
        if resp.status_code in (401, 403):
            raise AuthError(
                f"login rejected (HTTP {resp.status_code}); check username/password "
                "or whether the account now requires MFA"
                + (f": {detail}" if detail else "")
            )
        raise AuthError(f"authorization returned HTTP {resp.status_code}: {detail}")

    # 3. Start the sliding API session expiry timer.
    resp = client.post(
        f"{base}/hrportalapi//Security/Calculate",
        content=b"",
        headers=api_headers,
    )
    _check_response(resp, "session setup")
    if resp.status_code >= 400:
        raise AuthError(f"session setup returned HTTP {resp.status_code}")

    # 4. Submit the portal login form so portal pages/session are also valid.
    form = dict(fields)
    form[_USERNAME_FIELD] = username
    form[_PASSWORD_FIELD] = password
    form[_LOGIN_BUTTON_FIELD] = "Login"
    form.setdefault(_MFA_FIELD, "")
    resp = client.post(
        login_url,
        data=form,
        headers={
            "Accept": _HTML_ACCEPT,
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": base,
            "Referer": login_url,
            "Upgrade-Insecure-Requests": "1",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "same-origin",
            "Sec-Fetch-User": "?1",
        },
    )
    _check_response(resp, "portal login")
    if resp.status_code >= 400:
        raise AuthError(f"portal login returned HTTP {resp.status_code}")

    after_fields = parse_hidden_inputs(resp.text)
    redirect_url = after_fields.get("ctl00$cphContent$loginRedirectUrl", "").strip()
    if redirect_url:
        # Follow the post-login redirect the same way the login page JS does.
        try:
            client.get(
                urljoin(base + "/", redirect_url),
                headers={"Accept": _HTML_ACCEPT, "Referer": login_url},
            )
        except httpx.HTTPError:
            # The API session is already established; a failed portal page fetch
            # should not invalidate it.
            pass
    elif urlparse(str(resp.url)).path.rstrip("/").lower().endswith("/login.aspx"):
        raise AuthError(
            "portal login did not accept the credentials "
            "(check username/password or MFA requirements)"
        )
    # If the server issued a real redirect and we followed it to a non-login
    # page, that is also a successful portal login.

    if not _cookie(client, "SageHRWebApi_SessionKey"):
        raise AuthError(
            "login succeeded but no SageHRWebApi_SessionKey cookie was issued"
        )


# ---------------------------------------------------------------------------
# Session persistence


def save_session(client: httpx.Client, path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    cookies = {cookie.name: cookie.value for cookie in client.cookies.jar}
    data = {"cookies": cookies}
    tmp = path.with_suffix(".json.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def load_session(client: httpx.Client, path: Path, domain: str) -> bool:
    path = Path(path)
    if not path.exists():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        cookies = data.get("cookies")
        if not isinstance(cookies, dict):
            return False
    except (OSError, json.JSONDecodeError):
        return False
    for name, value in cookies.items():
        if isinstance(name, str) and isinstance(value, str) and value:
            client.cookies.set(name, value, domain=domain, path="/")
    return True


# ---------------------------------------------------------------------------
# Keyring credential storage


def account_name(config: Config, username: str | None = None) -> str:
    user = username if username is not None else config.username
    host = urlparse(config.base_url).netloc or config.base_url
    return f"{host}:{user}"


def store_password(config: Config, username: str, password: str) -> None:
    import keyring

    try:
        keyring.set_password(KEYRING_SERVICE, account_name(config, username), password)
    except Exception as exc:
        raise AuthError(f"could not store password in OS keyring: {exc}") from exc


def lookup_password(config: Config, username: str | None = None) -> str | None:
    import keyring

    try:
        return keyring.get_password(
            KEYRING_SERVICE, account_name(config, username)
        )
    except Exception as exc:
        raise AuthError(f"could not read password from OS keyring: {exc}") from exc
