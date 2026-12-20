import tempfile
import unittest
from pathlib import Path

from sagedl.store import Manifest


class ManifestTests(unittest.TestCase):
    def test_record_lookup_and_reopen(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sub" / "manifest.db"
            with Manifest(path) as m:
                self.assertEqual(m.count(), 0)
                self.assertFalse(m.is_downloaded(1))
                m.record(1, "Lohnscheine", 202612, "2026-12-16T13:01:43", "x.pdf", "abc", 10)
                self.assertTrue(m.is_downloaded(1))
                rec = m.get(1)
                self.assertIsNotNone(rec)
                self.assertEqual(rec.filename, "x.pdf")
                self.assertEqual(rec.period, 202612)
            # Reopen from disk and update an existing record.
            with Manifest(path) as m:
                self.assertTrue(m.is_downloaded(1))
                m.record(1, "Lohnscheine", 202612, "2026-12-16T13:01:43", "y.pdf", "def", 20)
                self.assertEqual(m.count(), 1)
                self.assertEqual(m.get(1).filename, "y.pdf")
                self.assertTrue(m.update_filename(1, "z.pdf"))
                self.assertFalse(m.update_filename(999, "nope.pdf"))
                self.assertEqual(m.get(1).filename, "z.pdf")

    def test_reset_selected_and_all(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.db"
            with Manifest(path) as m:
                m.record(1, "Lohnscheine", 202612, "2026-12-16T13:01:43", "a.pdf", "a", 1)
                m.record(2, "Lohnscheine", 202611, "2026-11-16T13:01:43", "b.pdf", "b", 1)
                removed = m.reset([1, 999])
                self.assertEqual([r.doc_id for r in removed], [1])
                self.assertFalse(m.is_downloaded(1))
                self.assertTrue(m.is_downloaded(2))
                removed_all = m.reset()
                self.assertEqual([r.doc_id for r in removed_all], [2])
                self.assertEqual(m.count(), 0)
                self.assertEqual(m.reset(), [])


if __name__ == "__main__":
    unittest.main()
