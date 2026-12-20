import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sagedl.capture import is_redacted_secret, parse_har
from sagedl.errors import CaptureError
from sagedl.cli import main


def _entry(url, headers=None, cookies=None, method="GET", post_text=None):
    request = {
        "method": method,
        "url": url,
        "headers": headers or [],
        "cookies": cookies or [],
    }
    if post_text is not None:
        request["postData"] = {"mimeType": "application/x-www-form-urlencoded", "text": post_text}
    return {"request": request, "response": {}}


class CaptureTests(unittest.TestCase):
    def _write_har(self, tmp, entries):
        p = Path(tmp) / "test.har"
        p.write_text(json.dumps({"log": {"entries": entries}}), encoding="utf-8")
        return p

    def test_extract_info(self):
        entries = [
            _entry(
                "https://portal.example.de/mportal/Login.aspx",
                headers=[{"name": "User-Agent", "value": "TestUA/1.0"}],
                cookies=[
                    {"name": "cf_clearance", "value": "old"},
                    {"name": "__cf_bm", "value": "bm1"},
                ],
            ),
            _entry(
                "https://portal.example.de/hrportalapi/AuthorizationInfo",
                cookies=[{"name": "cf_clearance", "value": "new"}],
            ),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            info = parse_har(self._write_har(tmp, entries))
        self.assertEqual(info.base_url, "https://portal.example.de")
        self.assertEqual(info.user_agent, "TestUA/1.0")
        self.assertEqual(info.cf_clearance, "new")
        self.assertEqual(info.cf_bm, "bm1")
        self.assertEqual(info.entry_count, 2)

    def test_cookie_header_fallback(self):
        entries = [
            _entry(
                "https://portal.example.de/mportal/Login.aspx",
                headers=[
                    {"name": "user-agent", "value": "UA"},
                    {"name": "Cookie", "value": "a=1; cf_clearance=fromheader; __cf_bm=bmh"},
                ],
            )
        ]
        with tempfile.TemporaryDirectory() as tmp:
            info = parse_har(self._write_har(tmp, entries))
        self.assertEqual(info.cf_clearance, "fromheader")
        self.assertEqual(info.cf_bm, "bmh")

    def test_extracts_username_and_password_from_login_form(self):
        body = (
            "__VIEWSTATE=abc&ctl00%24cphContent%24txtUsername=paha6339"
            "&ctl00%24cphContent%24txtPassword=s3cret%21&ctl00%24cphContent%24cmdLogin=Login"
        )
        entries = [
            _entry(
                "https://portal.example.de/mportal/Login.aspx",
                method="POST",
                post_text=body,
            )
        ]
        with tempfile.TemporaryDirectory() as tmp:
            info = parse_har(self._write_har(tmp, entries))
        self.assertEqual(info.username, "paha6339")
        self.assertEqual(info.password, "s3cret!")
        self.assertFalse(info.password_redacted)

    def test_extracts_credentials_from_authorization_json(self):
        entries = [
            _entry(
                "https://portal.example.de/hrportalapi//Authorization",
                method="POST",
                post_text='{"Username":"user1","Password":"pw1","NtAuthorization":false}',
            )
        ]
        with tempfile.TemporaryDirectory() as tmp:
            info = parse_har(self._write_har(tmp, entries))
        self.assertEqual(info.username, "user1")
        self.assertEqual(info.password, "pw1")

    def test_detects_redacted_password(self):
        entries = [
            _entry(
                "https://portal.example.de/hrportalapi//Authorization",
                method="POST",
                post_text='{"Username":"user1","Password":"*****","NtAuthorization":false}',
            )
        ]
        with tempfile.TemporaryDirectory() as tmp:
            info = parse_har(self._write_har(tmp, entries))
        self.assertEqual(info.username, "user1")
        self.assertEqual(info.password, "")
        self.assertTrue(info.password_redacted)
        self.assertTrue(is_redacted_secret("*****"))
        self.assertTrue(is_redacted_secret("[redacted]"))
        self.assertFalse(is_redacted_secret("realpass"))

    def test_import_har_cli_stores_password_in_keyring(self):
        import os

        entries = [
            _entry(
                "https://portal.example.de/mportal/Login.aspx",
                headers=[{"name": "User-Agent", "value": "UA/1"}],
                method="POST",
                post_text=(
                    "ctl00%24cphContent%24txtUsername=user1"
                    "&ctl00%24cphContent%24txtPassword=pw1"
                ),
            )
        ]
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            har = self._write_har(tmp, entries)
            env = {
                "SAGEDL_CONFIG_DIR": str(tmp_path / "cfg"),
                "SAGEDL_DATA_DIR": str(tmp_path / "data"),
            }
            import io
            from contextlib import redirect_stdout, redirect_stderr

            out, err = io.StringIO(), io.StringIO()
            with patch.dict(os.environ, env), patch(
                "sagedl.auth.store_password"
            ) as store, redirect_stdout(out), redirect_stderr(err):
                code = main(["import-har", str(har)])
            self.assertEqual(code, 0)
            self.assertTrue(store.called)
            self.assertEqual(store.call_args.args[1:], ("user1", "pw1"))
            self.assertIn("Username: user1", out.getvalue())
            self.assertIn("stored in OS keyring", out.getvalue())

    def test_invalid_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad.har"
            p.write_text("not json", encoding="utf-8")
            with self.assertRaises(CaptureError):
                parse_har(p)
            with self.assertRaises(CaptureError):
                parse_har(Path(tmp) / "missing.har")
            p.write_text("{}", encoding="utf-8")
            with self.assertRaises(CaptureError):
                parse_har(p)


if __name__ == "__main__":
    unittest.main()
