import tempfile
import unittest
from pathlib import Path

from sagedl.config import Config
from sagedl.renaming import rename_existing
from sagedl.store import Manifest


def _record(manifest, doc_id, filename, title="Lohnscheine", period=202612):
    manifest.record(
        doc_id=doc_id,
        title=title,
        period=period,
        created_on="2026-12-16T13:01:43.827",
        filename=filename,
        sha256="abc",
        size=10,
    )


class RenamingTests(unittest.TestCase):
    def test_rename_old_style_file_and_update_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out = tmp_path / "out"
            out.mkdir()
            old = "2026-12-2026-12-16_Lohnscheine.pdf"
            (out / old).write_bytes(b"pdf data")
            cfg = Config(base_url="https://portal.test", output_dir=str(out))
            with Manifest(tmp_path / "manifest.db") as manifest:
                _record(manifest, 1, old)
                result = rename_existing(cfg, manifest)
                self.assertEqual(result.renamed, [(old, "2026-12_Lohnscheine.pdf")])
                self.assertFalse((out / old).exists())
                self.assertEqual((out / "2026-12_Lohnscheine.pdf").read_bytes(), b"pdf data")
                self.assertEqual(manifest.get(1).filename, "2026-12_Lohnscheine.pdf")
                self.assertEqual(manifest.get(1).sha256, "abc")

    def test_collision_gets_suffix_and_existing_file_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out = tmp_path / "out"
            out.mkdir()
            old = "2026-12-2026-12-16_Lohnscheine.pdf"
            (out / old).write_bytes(b"old data")
            (out / "2026-12_Lohnscheine.pdf").write_bytes(b"existing")
            cfg = Config(base_url="https://portal.test", output_dir=str(out))
            with Manifest(tmp_path / "manifest.db") as manifest:
                _record(manifest, 1, old)
                result = rename_existing(cfg, manifest)
                self.assertEqual(
                    result.renamed, [(old, "2026-12_Lohnscheine-2.pdf")]
                )
                self.assertEqual(
                    (out / "2026-12_Lohnscheine.pdf").read_bytes(), b"existing"
                )
                self.assertEqual(
                    (out / "2026-12_Lohnscheine-2.pdf").read_bytes(), b"old data"
                )
                self.assertEqual(manifest.get(1).filename, "2026-12_Lohnscheine-2.pdf")

    def test_move_existing_file_into_type_subdirectory(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out = tmp_path / "out"
            out.mkdir()
            old = "2026-12-2026-12-16_Lohnscheine.pdf"
            (out / old).write_bytes(b"pdf data")
            cfg = Config(
                base_url="https://portal.test",
                output_dir=str(out),
                filename_template="{type}/{period}_{type}.pdf",
            )
            with Manifest(tmp_path / "manifest.db") as manifest:
                _record(manifest, 1, old)
                result = rename_existing(cfg, manifest)
                self.assertEqual(
                    result.renamed,
                    [(old, "Lohnscheine/2026-12_Lohnscheine.pdf")],
                )
                self.assertFalse((out / old).exists())
                target = out / "Lohnscheine" / "2026-12_Lohnscheine.pdf"
                self.assertEqual(target.read_bytes(), b"pdf data")
                self.assertEqual(
                    manifest.get(1).filename, "Lohnscheine/2026-12_Lohnscheine.pdf"
                )

    def test_already_correct_missing_and_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out = tmp_path / "out"
            out.mkdir()
            (out / "2026-12_Lohnscheine.pdf").write_bytes(b"a")
            (out / "2026-12-2026-12-16_Lohnscheine.pdf").write_bytes(b"b")
            cfg = Config(base_url="https://portal.test", output_dir=str(out))
            with Manifest(tmp_path / "manifest.db") as manifest:
                _record(manifest, 1, "2026-12_Lohnscheine.pdf")
                _record(manifest, 2, "2026-12-2026-12-16_Lohnscheine.pdf")
                _record(manifest, 3, "does-not-exist.pdf")

                dry = rename_existing(cfg, manifest, dry_run=True)
                self.assertEqual(dry.already_correct, 1)
                self.assertEqual(dry.missing, ["does-not-exist.pdf"])
                self.assertEqual(
                    dry.renamed,
                    [("2026-12-2026-12-16_Lohnscheine.pdf", "2026-12_Lohnscheine-2.pdf")],
                )
                # Dry run must not touch disk or manifest.
                self.assertTrue((out / "2026-12-2026-12-16_Lohnscheine.pdf").exists())
                self.assertFalse((out / "2026-12_Lohnscheine-2.pdf").exists())
                self.assertEqual(
                    manifest.get(2).filename, "2026-12-2026-12-16_Lohnscheine.pdf"
                )

                real = rename_existing(cfg, manifest)
                self.assertEqual(real.already_correct, 1)
                self.assertEqual(real.missing, ["does-not-exist.pdf"])
                self.assertFalse((out / "2026-12-2026-12-16_Lohnscheine.pdf").exists())
                self.assertTrue((out / "2026-12_Lohnscheine-2.pdf").exists())
                self.assertEqual(
                    manifest.get(2).filename, "2026-12_Lohnscheine-2.pdf"
                )


if __name__ == "__main__":
    unittest.main()
