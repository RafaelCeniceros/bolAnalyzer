"""Tests for review dependency helpers and PDF preview."""

from __future__ import annotations

import io
import unittest

import pandas as pd

from src.bol_analyzer import (
    DEP_BOL_CHOICE,
    DEP_BOL_MISSING,
    DEP_CATALOG,
    DEP_DUPLICATE,
    DEP_QUANTITY,
    DEP_RAILCAR,
    file_dependencies,
    row_dependencies_resolved,
)
from src.missing_bols import EntryCounter, augment_with_still_missing, classify_results
from src.pdf_preview import preview_available, render_pdf_page

try:
    import fitz
except ImportError:  # pragma: no cover
    fitz = None


def _base_row(**overrides):
    row = {
        "Entry #": "100",
        "Tracking Status": "Solved",
        "Railcar ID": "GATX",
        "Railcar Number": "12345",
        "Railcar Supplier": "PILOT",
        "Commodity": "PILOT B99",
        "Supplier's BOL": "ABC-123",
        "Shipped QTY (NET)": "1000 LB",
        "Quantity Alert": "",
        "Seal Numbers": "1,2",
        "Match Status": "matched",
        "Duplicate Reason": "",
        "Notes": "",
        "_BOL Choice Required": False,
        "_BOL Options": "[]",
    }
    row.update(overrides)
    return row


class FileDependenciesTests(unittest.TestCase):
    def test_clean_row_has_no_dependencies(self):
        self.assertEqual(file_dependencies(_base_row()), [])
        self.assertTrue(row_dependencies_resolved(_base_row()))

    def test_catalog_unmatched(self):
        deps = file_dependencies(_base_row(**{"Match Status": "unmatched"}))
        self.assertIn(DEP_CATALOG, deps)

    def test_bol_choice_required(self):
        deps = file_dependencies(_base_row(**{"_BOL Choice Required": True}))
        self.assertIn(DEP_BOL_CHOICE, deps)

    def test_quantity_alert(self):
        deps = file_dependencies(
            _base_row(**{"Quantity Alert": "ALERTA: no se encontró cantidad NET"})
        )
        self.assertIn(DEP_QUANTITY, deps)

    def test_invalid_railcar(self):
        deps = file_dependencies(
            _base_row(**{"Railcar ID": "XX", "Railcar Number": ""})
        )
        self.assertIn(DEP_RAILCAR, deps)

    def test_duplicate_is_listed_but_not_actionable_blocker(self):
        row = _base_row(**{"Tracking Status": "Duplicate", "Duplicate Reason": "Entry #9: seals"})
        deps = file_dependencies(row)
        self.assertIn(DEP_DUPLICATE, deps)
        self.assertTrue(row_dependencies_resolved(row))

    def test_missing_bol_number(self):
        deps = file_dependencies(
            _base_row(**{"Supplier's BOL": "", "Tracking Status": "New"})
        )
        self.assertIn(DEP_BOL_MISSING, deps)


class DuplicateReasonTests(unittest.TestCase):
    def test_solved_has_empty_duplicate_reason(self):
        from tests.test_missing_bols import _make_tracking_log, _row
        from src.missing_bols import load_tracking_log

        rows = [_row(1000, "GATX", "70811", commodity="US-EXP 1520?")]
        log = load_tracking_log(_make_tracking_log(rows))
        results = pd.DataFrame(
            [{"Railcar ID": "GATX", "Railcar Number": "70811", "Supplier's BOL": "", "Seal Numbers": "", "Notes": ""}]
        )
        classified = classify_results(results, log, pdf_text="", counter=EntryCounter(1000))
        self.assertEqual(classified.at[0, "Tracking Status"], "Solved")
        self.assertEqual(str(classified.at[0, "Duplicate Reason"]), "")


class FinalizeStillMissingTests(unittest.TestCase):
    def test_still_missing_only_at_finalize(self):
        from tests.test_missing_bols import _make_tracking_log, _row
        from src.missing_bols import load_tracking_log

        rows = [
            _row(10, "GATX", "111"),
            _row(20, "UTLX", "222"),
        ]
        log = load_tracking_log(_make_tracking_log(rows))
        reviewed = pd.DataFrame(
            [
                {
                    "Entry #": "10",
                    "Tracking Status": "Solved",
                    "Railcar ID": "GATX",
                    "Railcar Number": "111",
                    "Railcar Supplier": "ARRMAZ",
                    "Commodity": "US-EXP 1520?",
                    "Supplier's BOL": "X",
                    "Shipped QTY (NET)": "1 LB",
                    "Quantity Alert": "",
                    "Seal Numbers": "",
                    "Match Status": "matched",
                    "Duplicate Reason": "",
                    "Notes": "",
                    "Source File": "a.pdf",
                    "_BOL Options": "[]",
                    "_BOL Choice Required": False,
                    "_Upload Order": 0,
                }
            ]
        )
        final = augment_with_still_missing(reviewed, log)
        statuses = list(final["Tracking Status"])
        self.assertIn("Solved", statuses)
        self.assertIn("Still Missing", statuses)
        self.assertEqual(statuses.count("Still Missing"), 1)


@unittest.skipUnless(preview_available() and fitz is not None, "pymupdf not installed")
class PdfPreviewTests(unittest.TestCase):
    def test_render_pdf_page_returns_png(self):
        doc = fitz.open()
        page = doc.new_page(width=200, height=200)
        page.insert_text((20, 100), "Hello")
        pdf_bytes = doc.tobytes()
        doc.close()
        png = render_pdf_page(pdf_bytes, 0, zoom=1.0)
        self.assertTrue(png.startswith(b"\x89PNG"))


class RenameFilenameTests(unittest.TestCase):
    def test_renamed_pdf_filename(self):
        import re

        def _renamed_pdf_filename(entries, suffix: str) -> str:
            if isinstance(entries, str):
                parts = [p.strip() for p in entries.split(",") if p.strip()]
            else:
                parts = [str(p).strip() for p in entries if str(p).strip()]
            safe_parts = []
            for part in parts:
                cleaned = re.sub(r"[^\w.\-]+", "", part) or part
                safe_parts.append(cleaned)
            entry_label = ", ".join(safe_parts) if safe_parts else "Entry"
            safe_suffix = "BOL COA" if suffix == "BOL COA" else "BOL"
            return f"{entry_label} {safe_suffix}.pdf"

        self.assertEqual(_renamed_pdf_filename("104", "BOL"), "104 BOL.pdf")
        self.assertEqual(_renamed_pdf_filename("104", "BOL COA"), "104 BOL COA.pdf")
        self.assertEqual(
            _renamed_pdf_filename(["53000", "53001"], "BOL"),
            "53000, 53001 BOL.pdf",
        )
        self.assertEqual(
            _renamed_pdf_filename(["53000", "53001"], "BOL COA"),
            "53000, 53001 BOL COA.pdf",
        )


if __name__ == "__main__":
    unittest.main()
