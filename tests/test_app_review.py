from __future__ import annotations

import unittest

import pandas as pd
from streamlit.testing.v1 import AppTest

from src.bol_analyzer import RESULT_COLUMNS

try:
    import fitz
except ImportError:  # pragma: no cover
    fitz = None


def _pdf_bytes() -> bytes:
    doc = fitz.open()
    doc.new_page()
    data = doc.tobytes()
    doc.close()
    return data


def _row(status: str, source: str = "review.pdf") -> dict:
    row = {column: "" for column in RESULT_COLUMNS}
    row.update(
        {
            "Tracking Status": status,
            "Entry #": "10",
            "Railcar ID": "GATX",
            "Railcar Number": "12345",
            "Railcar Supplier": "PILOT",
            "Commodity": "B99",
            "Supplier's BOL": "BOL-1",
            "Shipped QTY (NET)": "178,000",
            "Shipper": "SHIP",
            "Match Status": "matched",
            "Duplicate Reason": "Entry #10: BOL match" if status == "Duplicate" else "",
            "Source File": source,
            "_BOL Options": '[{"label":"BOL","value":"BOL-1"}]',
            "_Quantity Options": '[{"value":"178,000","unit":"LB","label":"NET"}]',
            "_BOL Choice Required": False,
            "_Quantity Choice Required": False,
            "_Shipper Choice Required": False,
            "_Upload Order": 0,
        }
    )
    return row


@unittest.skipUnless(fitz is not None, "pymupdf not installed")
class ReviewAppTests(unittest.TestCase):
    def _app(self, rows: list[dict]) -> AppTest:
        data = _pdf_bytes()
        app = AppTest.from_file("app.py", default_timeout=30)
        app.run()
        app.session_state.catalog = pd.DataFrame(
            [{"Supplier": "PILOT", "Commodity": "B99", "Shipper": "SHIP"}]
        )
        app.session_state.review_queue = [
            {"source_file": "review.pdf", "pdf_bytes": data, "page_count": 1}
        ]
        app.session_state.pending_files = [
            {"source_file": "review.pdf", "pdf_bytes": data},
            {"source_file": "future.pdf", "pdf_bytes": data},
        ]
        app.session_state.pending_file_index = 1
        app.session_state.pipeline_status = "reviewing"
        app.session_state.review_results = {
            "review.pdf": pd.DataFrame(rows, columns=RESULT_COLUMNS)
        }
        app.session_state.review_index = 0
        app.session_state.review_validated = set()
        app.session_state.review_confirmed_rows = {}
        app.session_state.review_complete = False
        app.run()
        self.assertEqual(len(app.exception), 0)
        return app

    def test_normal_row_requires_guided_confirmation(self):
        app = self._app([_row("New")])
        self.assertIn("Confirmar este BOL", [button.label for button in app.button])
        # Only the current analyzed file is present although another is pending.
        self.assertEqual(len(app.session_state.review_queue), 1)
        self.assertEqual(len(app.session_state.pending_files), 2)

    def test_all_duplicate_offers_direct_skip(self):
        app = self._app([_row("Duplicate")])
        self.assertIn(
            "Confirmar duplicado y omitir documento",
            [button.label for button in app.button],
        )

    def test_mixed_file_validates_only_non_duplicate_rows(self):
        app = self._app([_row("Duplicate"), _row("New")])
        labels = [button.label for button in app.button]
        self.assertEqual(labels.count("Confirmar este BOL"), 1)
        self.assertNotIn("Confirmar duplicado y omitir documento", labels)


if __name__ == "__main__":
    unittest.main()
