import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from sagedl.cli import main
from sagedl.store import Manifest


class CliResetTests(unittest.TestCase):
    def _setup(self, tmp_path):
        out = tmp_path / "out"
        out.mkdir()
        config_dir = tmp_path / "config"
        data_dir = tmp_path / "data"
        config_dir.mkdir()
        data_dir.mkdir()
        (config_dir / "config.toml").write_text(
            f'base_url = "https://portal.test"\noutput_dir = "{out}"\n',
            encoding="utf-8",
        )
        manifest_path = data_dir / "manifest.db"
        with Manifest(manifest_path) as m:
            m.record(1, "Lohnscheine", 202612, "2026-12-16T13:01:43", "a.pdf", "a", 1)
            m.record(2, "Lohnscheine", 202611, "2026-11-16T13:01:43", "b.pdf", "b", 1)
        (out / "a.pdf").write_bytes(b"a")
        (out / "b.pdf").write_bytes(b"b")
        return out, manifest_path, config_dir, data_dir

    def _run(self, argv, config_dir, data_dir):
        env = {
            "SAGEDL_CONFIG_DIR": str(config_dir),
            "SAGEDL_DATA_DIR": str(data_dir),
        }
        buf_out, buf_err = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, env), redirect_stdout(buf_out), redirect_stderr(buf_err):
            code = main(argv)
        return code, buf_out.getvalue(), buf_err.getvalue()

    def test_reset_single_id_keeps_other_and_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, manifest_path, config_dir, data_dir = self._setup(Path(tmp))
            code, output, _ = self._run(
                ["reset", "--id", "1", "--yes"], config_dir, data_dir
            )
            self.assertEqual(code, 0)
            self.assertIn("Reset download state for 1 document(s)", output)
            with Manifest(manifest_path) as m:
                self.assertFalse(m.is_downloaded(1))
                self.assertTrue(m.is_downloaded(2))
                self.assertEqual(m.count(), 1)
            self.assertTrue((out / "a.pdf").exists())

    def test_reset_all_delete_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, manifest_path, config_dir, data_dir = self._setup(Path(tmp))
            code, output, _ = self._run(
                ["reset", "--all", "--delete-files", "--yes"], config_dir, data_dir
            )
            self.assertEqual(code, 0)
            self.assertIn("deleted 2 local file(s)", output)
            with Manifest(manifest_path) as m:
                self.assertEqual(m.count(), 0)
            self.assertFalse((out / "a.pdf").exists())
            self.assertFalse((out / "b.pdf").exists())

    def test_dry_run_and_abort_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, manifest_path, config_dir, data_dir = self._setup(Path(tmp))
            code, output, _ = self._run(
                ["reset", "--all", "--delete-files", "--dry-run"], config_dir, data_dir
            )
            self.assertEqual(code, 0)
            self.assertIn("Dry run", output)
            self.assertTrue((out / "a.pdf").exists())
            with Manifest(manifest_path) as m:
                self.assertEqual(m.count(), 2)

            with patch("builtins.input", return_value="n"):
                code, output, _ = self._run(["reset", "--all"], config_dir, data_dir)
            self.assertEqual(code, 0)
            self.assertIn("aborted", output)
            with Manifest(manifest_path) as m:
                self.assertEqual(m.count(), 2)


if __name__ == "__main__":
    unittest.main()
