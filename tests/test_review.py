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
    _document_bol_candidates,
    _resolve_supplier_bol,
    blank_result_row,
    clear_invalid_railcar_note,
    file_dependencies,
    normalize_railcar_fields,
    normalize_seal_numbers,
    railcar_fields_valid,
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

    def test_valid_railcar_ignores_stale_note(self):
        deps = file_dependencies(
            _base_row(Notes="Invalid or missing railcar ID/number.")
        )
        self.assertNotIn(DEP_RAILCAR, deps)

    def test_normalize_railcar_fields_split_combined(self):
        self.assertEqual(normalize_railcar_fields("GATX718540", ""), ("GATX", "718540"))
        self.assertEqual(normalize_railcar_fields("gatx", "718540"), ("GATX", "718540"))
        self.assertEqual(normalize_railcar_fields("GATX-718540", ""), ("GATX", "718540"))
        self.assertTrue(railcar_fields_valid("GATX", "718540"))
        self.assertFalse(railcar_fields_valid("XX", "1"))
        self.assertEqual(
            clear_invalid_railcar_note("Seals ok. Invalid or missing railcar ID/number."),
            "Seals ok.",
        )

    def test_normalize_seals_uses_comma_space_and_preserves_ranges(self):
        self.assertEqual(
            normalize_seal_numbers("73335; 73336\n73337 73340 - 73342"),
            "73335, 73336, 73337, 73340-73342",
        )

    def test_blank_manual_row_has_internal_columns_and_stable_identity(self):
        row = blank_result_row("manual.pdf", upload_order=7, row_id="manual:7")
        self.assertEqual(row["Source File"], "manual.pdf")
        self.assertEqual(row["Tracking Status"], "New")
        self.assertEqual(row["_Row ID"], "manual:7")
        self.assertEqual(row["_Match Fingerprint"], "")
        self.assertFalse(row["_Invalid BOL"])
        self.assertIn(DEP_RAILCAR, file_dependencies(row))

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

    def test_invalid_bol_has_no_blocking_dependencies(self):
        row = _base_row(
            **{
                "Tracking Status": "Invalid",
                "Railcar ID": "",
                "Railcar Number": "",
                "Supplier's BOL": "",
                "Match Status": "unmatched",
            }
        )
        self.assertEqual(file_dependencies(row), [])


class ShipmentOrderCandidateTests(unittest.TestCase):
    def test_document_references_are_two_candidates(self):
        text = (
            "Our References (Shipment / order) / "
            "4112583701 / 4514580772\nRailcar number UTLX200592"
        )
        candidates = _document_bol_candidates(text)
        self.assertIn(
            {"label": "SHIPMENT NUMBER", "value": "4112583701"}, candidates
        )
        self.assertIn(
            {"label": "ORDER NUMBER", "value": "4514580772"}, candidates
        )

    def test_joined_llm_value_is_not_kept_as_selection(self):
        candidates = _document_bol_candidates(
            "Our References (Shipment / order) / 4112583701 / 4514580772"
        )
        item = {
            "railcar_supplier": "SOLVAY",
            "suppliers_bol": "4112583701/4514580772",
            "bol_candidates": [
                {
                    "label": "OUR REFERENCES (SHIPMENT / ORDER)",
                    "value": "4112583701/4514580772",
                }
            ],
        }
        options, required = _resolve_supplier_bol(item, candidates, {})
        self.assertTrue(required)
        self.assertEqual(item["suppliers_bol"], "")
        self.assertEqual(
            {option["value"] for option in options},
            {"4112583701", "4514580772"},
        )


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
