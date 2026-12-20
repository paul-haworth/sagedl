import json
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import httpx

from sagedl.auth import perform_login
from sagedl.client import SageClient
from sagedl.config import Config
from sagedl.errors import AuthError, CloudflareError

BASE = "https://portal.test"
DB_KEY = "db-key-123"
SESSION_KEY = "session-key-456"


class FakePortal:
    def __init__(self):
        self.requests = []
        self.authorization_posts = 0
        self.expire_api = False
        self.reject_credentials = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = urlparse(str(request.url))
        path = url.path
        self.requests.append((request.method, path, request))
        if path == "/mportal/Login.aspx" and request.method == "GET":
            html = (
                '<input type="hidden" name="__VIEWSTATE" value="vs" />'
                '<input type="hidden" name="__VIEWSTATEGENERATOR" value="gen" />'
                '<input type="hidden" name="__EVENTVALIDATION" value="ev" />'
                '<input type="hidden" name="ctl00$cphContent$hfNTLoginFailed" value="0" />'
                '<input type="hidden" name="ctl00$cphContent$loginRedirectUrl" value="" />'
            )
            return httpx.Response(
                200,
                headers=[
                    ("content-type", "text/html; charset=utf-8"),
                    ("set-cookie", f"SageHR-WebApiDatabaseConnection={DB_KEY}; path=/; HttpOnly"),
                ],
                content=html.encode(),
                request=request,
            )
        if path == "/hrportalapi//Authorization" and request.method == "POST":
            self.authorization_posts += 1
            if self.reject_credentials:
                return httpx.Response(401, content=b"", request=request)
            payload = json.loads(request.content)
            if payload.get("Username") == "user" and payload.get("Password") == "pw":
                return httpx.Response(
                    204,
                    headers=[
                        (
                            "set-cookie",
                            f"SageHRWebApi_SessionKey={SESSION_KEY}; path=/; HttpOnly; Secure; SameSite=Strict",
                        )
                    ],
                    content=b"",
                    request=request,
                )
            return httpx.Response(401, content=b"", request=request)
        if path == "/hrportalapi//Security/Calculate" and request.method == "POST":
            expires = int(time.time() * 1000) + 20 * 60 * 1000
            return httpx.Response(
                204,
                headers=[("set-cookie", f"SageHRWebApi_Expiration={expires}; path=/")],
                content=b"",
                request=request,
            )
        if path == "/mportal/Login.aspx" and request.method == "POST":
            form = parse_qs(request.content.decode())
            ok = (
                form.get("__VIEWSTATE") == ["vs"]
                and form.get("ctl00$cphContent$txtUsername") == ["user"]
                and form.get("ctl00$cphContent$txtPassword") == ["pw"]
                and form.get("ctl00$cphContent$cmdLogin") == ["Login"]
            )
            redirect = "/mportal/Content/Home.aspx" if ok else ""
            html = (
                '<input type="hidden" name="ctl00$cphContent$loginRedirectUrl" '
                f'value="{redirect}" />'
            )
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                content=html.encode(),
                request=request,
            )
        if path == "/mportal/Content/Home.aspx":
            return httpx.Response(200, content=b"<html>home</html>", request=request)
        if self.expire_api or f"SageHRWebApi_SessionKey={SESSION_KEY}" not in request.headers.get(
            "cookie", ""
        ):
            self.expire_api = False
            return httpx.Response(401, content=b"", request=request)
        if path == "/hrportalapi/AuthorizationInfo":
            return httpx.Response(
                200,
                headers={"content-type": "application/json; charset=utf-8"},
                content=json.dumps(
                    {"EmployeeKey": {"MdNr": 208, "AnNr": 6339}}
                ).encode(),
                request=request,
            )
        if path == "/hrportalapi/Employee/Pay/Documents":
            query = parse_qs(url.query)
            if "id" in query:
                return httpx.Response(
                    200,
                    headers={"content-type": "application/pdf"},
                    content=b"%PDF-1.4 fake pdf",
                    request=request,
                )
            return httpx.Response(
                200,
                headers={"content-type": "application/json; charset=utf-8"},
                content=json.dumps(
                    [{"ID": 1, "RptPeriode": 202612, "Name": "Lohnscheine"}]
                ).encode(),
                request=request,
            )
        return httpx.Response(404, content=b"not found", request=request)


class AuthClientTests(unittest.TestCase):
    def _config(self):
        return Config(
            base_url=BASE,
            username="user",
            cloudflare_user_agent="TestUA/1.0",
            cf_clearance="cf-cookie",
        )

    def _client(self, portal):
        transport = httpx.MockTransport(portal.handler)
        return httpx.Client(transport=transport, follow_redirects=True)

    def test_perform_login_sequence(self):
        portal = FakePortal()
        http = self._client(portal)
        cfg = self._config()
        http.cookies.set("cf_clearance", "cf-cookie", domain="portal.test", path="/")
        perform_login(http, cfg, "user", "pw")

        paths = [(m, p) for m, p, _ in portal.requests]
        self.assertEqual(
            paths,
            [
                ("GET", "/mportal/Login.aspx"),
                ("POST", "/hrportalapi//Authorization"),
                ("POST", "/hrportalapi//Security/Calculate"),
                ("POST", "/mportal/Login.aspx"),
                ("GET", "/mportal/Content/Home.aspx"),
            ],
        )
        self.assertEqual(http.cookies.get("SageHRWebApi_SessionKey"), SESSION_KEY)
        self.assertTrue(http.cookies.get("SageHRWebApi_Expiration"))

        auth_req = portal.requests[1][2]
        self.assertEqual(auth_req.headers["SageHR-Culture"], "en-GB")
        self.assertEqual(auth_req.headers["SageHR-WebApiDatabaseConnection"], DB_KEY)
        self.assertEqual(auth_req.headers["User-Agent"], "TestUA/1.0")
        self.assertIn("cf_clearance=cf-cookie", auth_req.headers["cookie"])
        body = json.loads(auth_req.content)
        self.assertEqual(
            body, {"Username": "user", "Password": "pw", "NtAuthorization": False}
        )

        login_req = portal.requests[3][2]
        form = parse_qs(login_req.content.decode())
        self.assertEqual(form["__VIEWSTATEGENERATOR"], ["gen"])

    def test_perform_login_rejected(self):
        portal = FakePortal()
        portal.reject_credentials = True
        http = self._client(portal)
        with self.assertRaises(AuthError):
            perform_login(http, self._config(), "user", "wrong")

    def test_client_end_to_end_and_session_reuse(self):
        portal = FakePortal()
        cfg = self._config()
        with tempfile.TemporaryDirectory() as tmp:
            session_file = Path(tmp) / "session.json"
            client = SageClient(cfg, http_client=self._client(portal))
            with patch("sagedl.auth.lookup_password", return_value="pw") as lookup:
                client.ensure_authenticated(session_file)
                lookup.assert_called_once()
            self.assertTrue(session_file.exists())
            self.assertEqual(stat.S_IMODE(session_file.stat().st_mode), 0o600)

            self.assertEqual(client.employee_key(), (208, 6339))
            docs = client.list_documents(208, 6339)
            self.assertEqual(docs[0]["ID"], 1)
            self.assertEqual(client.download_document(1), b"%PDF-1.4 fake pdf")

            doc_reqs = [r for m, p, r in portal.requests if p == "/hrportalapi/Employee/Pay/Documents"]
            self.assertGreaterEqual(len(doc_reqs), 2)
            self.assertEqual(doc_reqs[-1].url.params["id"], "1")
            self.assertEqual(doc_reqs[-1].url.params["inline"], "false")

            # A fresh client reuses the saved session without logging in again.
            portal2 = FakePortal()
            client2 = SageClient(cfg, http_client=self._client(portal2))
            client2.ensure_authenticated(session_file)
            self.assertEqual(portal2.requests, [])
            self.assertEqual(client2.employee_key(), (208, 6339))

    def test_relogin_once_on_expired_session(self):
        portal = FakePortal()
        cfg = self._config()
        with tempfile.TemporaryDirectory() as tmp:
            session_file = Path(tmp) / "session.json"
            client = SageClient(cfg, http_client=self._client(portal))
            with patch("sagedl.auth.lookup_password", return_value="pw"):
                client.ensure_authenticated(session_file)
                portal.expire_api = True

                def call():
                    return client.list_documents(*client.employee_key())

                docs = client.call_with_relogin(session_file, call)
            self.assertEqual(docs[0]["ID"], 1)
            self.assertEqual(portal.authorization_posts, 2)

    def test_cloudflare_challenge(self):
        cfg = self._config()
        cfg.cf_clearance = ""

        def handler(request):
            return httpx.Response(
                403,
                headers={"content-type": "text/html"},
                content=b"<html>Just a moment... challenge-platform</html>",
                request=request,
            )

        client = SageClient(
            cfg, http_client=httpx.Client(transport=httpx.MockTransport(handler))
        )
        with self.assertRaises(CloudflareError):
            client.authorization_info()


if __name__ == "__main__":
    unittest.main()
