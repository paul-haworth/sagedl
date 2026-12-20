import tempfile
import unittest
from pathlib import Path

from sagedl.config import (
    DEFAULT_FILENAME_TEMPLATE,
    LEGACY_FILENAME_TEMPLATE,
    load_config,
    save_config,
)


class ConfigTests(unittest.TestCase):
    def test_legacy_template_is_migrated_on_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.toml"
            p.write_text(
                f'base_url = "https://portal.test"\n'
                f'filename_template = "{LEGACY_FILENAME_TEMPLATE}"\n',
                encoding="utf-8",
            )
            cfg = load_config(p)
        self.assertEqual(cfg.filename_template, DEFAULT_FILENAME_TEMPLATE)
        self.assertEqual(cfg.filename_template, "{period}_{type}.pdf")

    def test_custom_template_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.toml"
            p.write_text(
                'base_url = "https://portal.test"\n'
                'filename_template = "{period}_{id}.pdf"\n',
                encoding="utf-8",
            )
            cfg = load_config(p)
        self.assertEqual(cfg.filename_template, "{period}_{id}.pdf")

    def test_save_and_reload_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.toml"
            cfg = load_config(p)
            self.assertEqual(cfg.filename_template, "{period}_{type}.pdf")
            save_config(cfg, p)
            cfg2 = load_config(p)
            self.assertEqual(cfg2.filename_template, "{period}_{type}.pdf")


if __name__ == "__main__":
    unittest.main()
