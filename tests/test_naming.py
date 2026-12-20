import tempfile
import unittest
from pathlib import Path

from sagedl.config import DEFAULT_FILENAME_TEMPLATE
from sagedl.naming import (
    format_date,
    format_period,
    render_filename,
    sanitize_component,
    unique_path,
)


class NamingTests(unittest.TestCase):
    def test_format_period(self):
        self.assertEqual(format_period(202612), "2026-12")
        self.assertEqual(format_period("202110"), "2021-10")
        self.assertEqual(format_period(None), "unknown-period")
        self.assertEqual(format_period(0), "unknown-period")

    def test_format_date(self):
        self.assertEqual(format_date("2026-12-16T13:01:43.827"), "2026-12-16")
        self.assertEqual(format_date("2021-10-18T12:44:18"), "2021-10-18")
        self.assertEqual(format_date(None), "unknown-date")

    def test_sanitize_component(self):
        self.assertEqual(sanitize_component("Entgeltnachweis SV"), "Entgeltnachweis_SV")
        self.assertEqual(sanitize_component("a/b:c*d?"), "a_b_c_d")
        self.assertEqual(sanitize_component("  ..Lohnscheine.. "), "Lohnscheine")

    def test_render_filename_example(self):
        doc = {
            "ID": 183331,
            "RptPeriode": 202612,
            "Name": "Lohnscheine",
            "CreatedOn": "2026-12-16T13:01:43.827",
        }
        self.assertEqual(
            render_filename("{period}-{date}_{type}.pdf", doc),
            "2026-12-2026-12-16_Lohnscheine.pdf",
        )

    def test_default_template_has_no_creation_date(self):
        doc = {
            "ID": 183331,
            "RptPeriode": 202612,
            "Name": "Lohnscheine",
            "CreatedOn": "2026-12-16T13:01:43.827",
        }
        self.assertEqual(DEFAULT_FILENAME_TEMPLATE, "{period}_{type}.pdf")
        self.assertEqual(
            render_filename(DEFAULT_FILENAME_TEMPLATE, doc),
            "2026-12_Lohnscheine.pdf",
        )

    def test_subdirectory_template(self):
        doc = {
            "ID": 183331,
            "RptPeriode": 202612,
            "Name": "Lohnscheine",
            "CreatedOn": "2026-12-16T13:01:43.827",
        }
        self.assertEqual(
            render_filename("{type}/{period}_{type}.pdf", doc),
            "Lohnscheine/2026-12_Lohnscheine.pdf",
        )
        self.assertEqual(
            render_filename("Docs\\{period}\\{type}.pdf", doc),
            "Docs/2026-12/Lohnscheine.pdf",
        )

    def test_subdirectory_template_rejects_traversal_and_absolute_paths(self):
        from sagedl.errors import NamingError

        doc = {"ID": 1, "RptPeriode": 202612, "Name": "Lohnscheine"}
        for template in ("../{period}.pdf", "/{period}.pdf", "{type}//{period}.pdf"):
            with self.assertRaises(NamingError, msg=template):
                render_filename(template, doc)

    def test_render_filename_spaces_in_type(self):
        doc = {
            "ID": 1,
            "RptPeriode": 202606,
            "Name": "Entgeltnachweis SV",
            "CreatedOn": "2026-06-19T12:22:48.423",
        }
        self.assertEqual(
            render_filename("{period}-{date}_{type}.pdf", doc),
            "2026-06-2026-06-19_Entgeltnachweis_SV.pdf",
        )

    def test_render_filename_unknown_placeholder(self):
        from sagedl.errors import NamingError

        with self.assertRaises(NamingError):
            render_filename("{nope}.pdf", {"ID": 1})

    def test_unique_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            self.assertEqual(unique_path(d, "a.pdf"), d / "a.pdf")
            (d / "a.pdf").write_bytes(b"x")
            self.assertEqual(unique_path(d, "a.pdf"), d / "a-2.pdf")
            (d / "a-2.pdf").write_bytes(b"x")
            self.assertEqual(unique_path(d, "a.pdf"), d / "a-3.pdf")
            (d / "Sub").mkdir()
            (d / "Sub" / "b.pdf").write_bytes(b"x")
            self.assertEqual(unique_path(d, "Sub/b.pdf"), d / "Sub" / "b-2.pdf")
            self.assertEqual(unique_path(d, "New/b.pdf"), d / "New" / "b.pdf")


if __name__ == "__main__":
    unittest.main()
