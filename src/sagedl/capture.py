"""Parse a Firefox HAR capture to extract portal URL, browser headers and cookies."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .errors import CaptureError


@dataclass
class CaptureInfo:
    base_url: str
    user_agent: str
    cf_clearance: str
    cf_bm: str
    entry_count: int
    username: str = ""
    password: str = ""
    password_redacted: bool = False


_COOKIE_PAIR = re.compile(r"\s*([^=;\s]+)=([^;]*)")


def is_redacted_secret(value: str) -> bool:
    """Return True if a captured credential looks like a redaction placeholder."""
    text = value.strip()
    return bool(text) and (
        bool(re.fullmatch(r"[*•●]+", text))
        or text.lower() in {"redacted", "<redacted>", "[redacted]"}
    )


def _cookies_from_header(value: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for part in value.split(";"):
        m = _COOKIE_PAIR.match(part)
        if m:
            result[m.group(1)] = m.group(2)
    return result


def _entries(data: dict) -> list[dict]:
    try:
        entries = data["log"]["entries"]
    except (KeyError, TypeError) as exc:
        raise CaptureError("file does not look like a HAR (missing log.entries)") from exc
    if not isinstance(entries, list) or not entries:
        raise CaptureError("HAR contains no requests")
    return entries


def parse_har(path: str | Path) -> CaptureInfo:
    path = Path(path)
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError as exc:
        raise CaptureError(f"cannot read {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise CaptureError(f"{path} is not valid JSON: {exc}") from exc

    entries = _entries(data)

    login_origin = ""
    api_origin = ""
    fallback_origin = ""
    origins: dict[str, int] = {}
    user_agent = ""
    cookies: dict[str, str] = {}
    username_candidates: list[str] = []
    password_candidates: list[str] = []

    for entry in entries:
        req = entry.get("request") or {}
        url = str(req.get("url", ""))
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""

        if origin:
            origins[origin] = origins.get(origin, 0) + 1
            if not fallback_origin:
                fallback_origin = origin
        if "/mportal/Login.aspx" in url and not login_origin and origin:
            login_origin = origin
        if "/hrportalapi/" in url and not api_origin and origin:
            api_origin = origin

        headers = {
            str(h.get("name", "")).lower(): str(h.get("value", ""))
            for h in (req.get("headers") or [])
            if isinstance(h, dict)
        }
        if not user_agent and headers.get("user-agent"):
            user_agent = headers["user-agent"]

        req_cookies: dict[str, str] = {}
        for c in req.get("cookies") or []:
            if isinstance(c, dict) and c.get("name") is not None:
                req_cookies[str(c["name"])] = str(c.get("value", ""))
        if not req_cookies and headers.get("cookie"):
            req_cookies = _cookies_from_header(headers["cookie"])
        for name in ("cf_clearance", "__cf_bm"):
            if req_cookies.get(name):
                cookies[name] = req_cookies[name]

        # Extract credentials from the login page form post and the JSON
        # Authorization request if the HAR recorded their request bodies.
        if str(req.get("method", "")).upper() == "POST":
            body = str((req.get("postData") or {}).get("text", "") or "")
            if body:
                if "/mportal/Login.aspx" in url:
                    form = parse_qs(body, keep_blank_values=True)
                    user = form.get("ctl00$cphContent$txtUsername", [""])[0]
                    pwd = form.get("ctl00$cphContent$txtPassword", [""])[0]
                    if user:
                        username_candidates.append(str(user))
                    if pwd:
                        password_candidates.append(str(pwd))
                if "/Authorization" in parsed.path:
                    try:
                        payload = json.loads(body)
                    except json.JSONDecodeError:
                        payload = None
                    if isinstance(payload, dict):
                        user = payload.get("Username") or payload.get("username") or ""
                        pwd = payload.get("Password") or payload.get("password") or ""
                        if user:
                            username_candidates.append(str(user))
                        if pwd:
                            password_candidates.append(str(pwd))

    username = next(
        (u for u in username_candidates if not is_redacted_secret(u)), ""
    )
    plain_passwords = [p for p in password_candidates if not is_redacted_secret(p)]
    password = plain_passwords[0] if plain_passwords else ""
    password_redacted = bool(password_candidates) and not password

    base_url = login_origin or api_origin
    if not base_url:
        # Fall back to the most common origin that looks like the portal.
        candidates = [
            o for o in origins if o.startswith(("http://", "https://")) and "cloudflare" not in o
        ]
        if candidates:
            base_url = max(candidates, key=lambda o: origins[o])
        elif fallback_origin:
            base_url = fallback_origin

    if not base_url:
        raise CaptureError("could not determine the portal base URL from the HAR")

    return CaptureInfo(
        base_url=base_url,
        user_agent=user_agent,
        cf_clearance=cookies.get("cf_clearance", ""),
        cf_bm=cookies.get("__cf_bm", ""),
        entry_count=len(entries),
        username=username,
        password=password,
        password_redacted=password_redacted,
    )
