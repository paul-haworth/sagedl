import tempfile
import unittest
from pathlib import Path

from sagedl.config import Config
from sagedl.store import Manifest
from sagedl.sync import run_sync


class FakeClient:
    def __init__(self, docs):
        self.docs = docs
        self.downloaded = []

    def call_with_relogin(self, session_file, func):
        return func()

    def employee_key(self):
        return 208, 6339

    def list_documents(self, md_nr, an_nr):
        return self.docs

    def download_document(self, doc_id):
        self.downloaded.append(doc_id)
        return b"%PDF-1.4 " + str(doc_id).encode()


DOCS = [
    {
        "ID": 183331,
        "RptPeriode": 202612,
        "Name": "Lohnscheine",
        "Released": True,
        "CreatedOn": "2026-12-16T13:01:43.827",
        "ToBeDeleted": False,
    },
    {
        "ID": 174901,
        "RptPeriode": 202606,
        "Name": "Lohnscheine",
        "Released": True,
        "CreatedOn": "2026-06-19T12:14:33.593",
        "ToBeDeleted": False,
    },
    {
        "ID": 5,
        "RptPeriode": 202605,
        "Name": "Entgeltnachweis SV",
        "Released": False,
        "CreatedOn": "2026-05-01T10:00:00",
        "ToBeDeleted": False,
    },
    {
        "ID": 6,
        "RptPeriode": 202604,
        "Name": "Korrekturlohnscheine",
        "Released": True,
        "CreatedOn": "2026-04-01T10:00:00",
        "ToBeDeleted": True,
    },
]


class SyncTests(unittest.TestCase):
    def test_download_all_once_then_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = Config(base_url="https://portal.test", output_dir=str(tmp_path / "out"))
            client = FakeClient(DOCS)
            manifest_path = tmp_path / "manifest.db"

            with Manifest(manifest_path) as manifest:
                result = run_sync(cfg, client, manifest, tmp_path / "session.json")
            self.assertEqual(result.total_documents, 4)
            self.assertEqual(result.skipped_filtered, 2)
            self.assertEqual(len(result.downloaded), 2)
            self.assertEqual(sorted(client.downloaded), [174901, 183331])
            out = tmp_path / "out"
            self.assertTrue((out / "2026-12_Lohnscheine.pdf").exists())
            self.assertTrue((out / "2026-06_Lohnscheine.pdf").exists())

            with Manifest(manifest_path) as manifest:
                result2 = run_sync(cfg, client, manifest, tmp_path / "session.json")
            self.assertEqual(result2.already_downloaded, 2)
            self.assertEqual(len(result2.downloaded), 0)
            self.assertEqual(len(client.downloaded), 2)

    def test_dry_run_and_since(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = Config(base_url="https://portal.test", output_dir=str(tmp_path / "out"))
            client = FakeClient(DOCS)
            with Manifest(tmp_path / "manifest.db") as manifest:
                result = run_sync(
                    cfg,
                    client,
                    manifest,
                    tmp_path / "session.json",
                    dry_run=True,
                    since="2026-12",
                )
                self.assertEqual(manifest.count(), 0)
            self.assertEqual(len(result.would_download), 1)
            self.assertIn("183331", result.would_download[0])
            self.assertEqual(client.downloaded, [])
            self.assertFalse((tmp_path / "out").exists())

    def test_subdirectory_template(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = Config(
                base_url="https://portal.test",
                output_dir=str(tmp_path / "out"),
                filename_template="{type}/{period}_{type}.pdf",
            )
            docs = [
                DOCS[0],
                {
                    "ID": 7,
                    "RptPeriode": 202606,
                    "Name": "Entgeltnachweis SV",
                    "Released": True,
                    "CreatedOn": "2026-06-19T12:22:48.423",
                    "ToBeDeleted": False,
                },
            ]
            client = FakeClient(docs)
            manifest_path = tmp_path / "manifest.db"
            with Manifest(manifest_path) as manifest:
                result = run_sync(cfg, client, manifest, tmp_path / "session.json")
                self.assertEqual(len(result.downloaded), 2)
                self.assertEqual(
                    manifest.get(183331).filename,
                    "Lohnscheine/2026-12_Lohnscheine.pdf",
                )
                self.assertEqual(
                    manifest.get(7).filename,
                    "Entgeltnachweis_SV/2026-06_Entgeltnachweis_SV.pdf",
                )
            out = tmp_path / "out"
            self.assertTrue((out / "Lohnscheine" / "2026-12_Lohnscheine.pdf").exists())
            self.assertTrue(
                (out / "Entgeltnachweis_SV" / "2026-06_Entgeltnachweis_SV.pdf").exists()
            )

    def test_collision_gets_suffix(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out = tmp_path / "out"
            out.mkdir()
            (out / "2026-12_Lohnscheine.pdf").write_bytes(b"existing")
            cfg = Config(base_url="https://portal.test", output_dir=str(out))
            client = FakeClient([DOCS[0]])
            with Manifest(tmp_path / "manifest.db") as manifest:
                result = run_sync(cfg, client, manifest, tmp_path / "session.json")
            self.assertEqual(len(result.downloaded), 1)
            self.assertIn("2026-12_Lohnscheine-2.pdf", result.downloaded[0])
            self.assertEqual(
                (out / "2026-12_Lohnscheine.pdf").read_bytes(), b"existing"
            )
            self.assertTrue((out / "2026-12_Lohnscheine-2.pdf").exists())


if __name__ == "__main__":
    unittest.main()
