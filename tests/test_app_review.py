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
        labels = [box.label for box in app.selectbox]
        self.assertIn("Railcar ID", labels)
        self.assertIn("Railcar Number", labels)
        self.assertNotIn(
            "Aplicar Supplier + Commodity a todos los BOLs de este archivo",
            [checkbox.label for checkbox in app.checkbox],
        )
        # Only the current analyzed file is present although another is pending.
        self.assertEqual(len(app.session_state.review_queue), 1)
        self.assertEqual(len(app.session_state.pending_files), 2)

    def test_duplicate_has_per_row_confirmation_and_false_positive(self):
        app = self._app([_row("Duplicate")])
        self.assertIn(
            "No es duplicado (falso positivo)",
            [button.label for button in app.button],
        )
        self.assertIn(
            "Confirmo que este BOL es un duplicado",
            [checkbox.label for checkbox in app.checkbox],
        )

    def test_mixed_file_guides_duplicate_and_normal_rows(self):
        app = self._app([_row("Duplicate"), _row("New")])
        labels = [button.label for button in app.button]
        self.assertEqual(labels.count("Confirmar este BOL"), 2)
        self.assertNotIn("Confirmar duplicado y omitir documento", labels)

    def test_seals_are_editable_and_normalized_on_confirmation(self):
        app = self._app([_row("New")])
        seals = next(box for box in app.text_input if box.label == "Seal Numbers")
        seals.input("73335; 73336\n73337 73340 - 73342")
        next(
            button for button in app.button if button.label == "Confirmar este BOL"
        ).click().run()
        self.assertEqual(
            app.session_state.review_results["review.pdf"].at[0, "Seal Numbers"],
            "73335, 73336, 73337, 73340-73342",
        )

    def test_search_and_add_multiple_manual_bols(self):
        app = self._app([_row("New")])
        self.assertIn(
            "Buscar Missing BOLs / duplicados",
            [button.label for button in app.button],
        )
        next(
            button
            for button in app.button
            if button.label == "Agregar otro BOL a este archivo"
        ).click().run()
        self.assertEqual(len(app.session_state.review_results["review.pdf"]), 2)
        next(
            button
            for button in app.button
            if button.label == "Agregar otro BOL a este archivo"
        ).click().run()
        frame = app.session_state.review_results["review.pdf"]
        self.assertEqual(len(frame), 3)
        self.assertEqual(frame.at[1, "_Row ID"], "review.pdf:manual:0")
        self.assertEqual(frame.at[2, "_Row ID"], "review.pdf:manual:1")

    def test_adding_manual_bol_returns_validated_file_to_pending(self):
        app = self._app([_row("New")])
        app.session_state.review_validated = {"review.pdf"}
        app.run()
        next(
            button
            for button in app.button
            if button.label == "Agregar otro BOL a este archivo"
        ).click().run()
        self.assertNotIn("review.pdf", app.session_state.review_validated)

    def test_tracking_question_mark_requires_clean_commodity(self):
        row = _row("Solved")
        row["Railcar Supplier"] = "PILOT"
        row["Commodity"] = "LUBEOIL?"
        app = self._app([row])

        confirm = next(
            button for button in app.button if button.label == "Confirmar este BOL"
        )
        confirm.click().run()

        self.assertTrue(
            any("contiene `?`" in error.value for error in app.error),
            [error.value for error in app.error],
        )
        self.assertTrue(
            any("Datos prioritarios del Missing BOL" in info.value for info in app.info)
        )

    def test_apply_all_only_appears_for_multiple_actionable_bols(self):
        app = self._app([_row("New"), _row("New")])
        labels = [checkbox.label for checkbox in app.checkbox]
        self.assertEqual(
            labels.count(
                "Aplicar Supplier + Commodity a todos los BOLs de este archivo"
            ),
            2,
        )

    def test_validate_keeps_file_visible_until_explicit_continue(self):
        app = self._app([_row("New")])
        next(
            button for button in app.button if button.label == "Confirmar este BOL"
        ).click().run()
        next(
            button for button in app.button if button.label == "Validar archivo"
        ).click().run()

        self.assertEqual(len(app.session_state.review_queue), 1)
        self.assertEqual(app.session_state.pending_file_index, 1)
        self.assertIn("review.pdf", app.session_state.review_validated)
        downloads = app.get("download_button")
        renamed = [
            button
            for button in downloads
            if button.label == "Descargar PDF renombrado"
        ]
        self.assertEqual(len(renamed), 1)
        self.assertFalse(renamed[0].disabled)
        self.assertIn(
            "Continuar al siguiente archivo", [button.label for button in app.button]
        )

    def test_invalid_new_bol_reaches_final_results_without_entry(self):
        app = self._app([_row("New")])
        data = _pdf_bytes()
        app.session_state.pending_files = [
            {"source_file": "review.pdf", "pdf_bytes": data}
        ]
        app.session_state.pending_file_index = 1
        app.run()

        next(
            checkbox
            for checkbox in app.checkbox
            if checkbox.label == "Marcar este New BOL como no válido"
        ).check().run()
        frame = app.session_state.review_results["review.pdf"]
        self.assertEqual(frame.at[0, "Tracking Status"], "Invalid")
        self.assertEqual(frame.at[0, "Entry #"], "")

        next(
            button for button in app.button if button.label == "Validar archivo"
        ).click().run()
        next(
            button
            for button in app.button
            if button.label == "Terminar revisión de archivos"
        ).click().run()

        self.assertEqual(app.session_state.ui_step, 4)
        self.assertTrue(app.session_state.review_complete)
        self.assertEqual(
            app.session_state.results.at[0, "Tracking Status"], "Invalid"
        )
        self.assertEqual(app.session_state.results.at[0, "Entry #"], "")

    def test_invalid_new_bol_does_not_consume_next_entry(self):
        app = self._app([_row("New"), _row("New")])
        invalid_boxes = [
            checkbox
            for checkbox in app.checkbox
            if checkbox.label == "Marcar este New BOL como no válido"
        ]
        invalid_boxes[0].check().run()
        frame = app.session_state.review_results["review.pdf"]
        self.assertEqual(frame.at[0, "Tracking Status"], "Invalid")
        self.assertEqual(frame.at[0, "Entry #"], "")
        self.assertEqual(frame.at[1, "Tracking Status"], "New")
        self.assertEqual(frame.at[1, "Entry #"], "1")

    def test_final_report_renders_invalid_status(self):
        app = self._app([_row("Invalid")])
        app.session_state.results = pd.DataFrame(
            [_row("Invalid")], columns=RESULT_COLUMNS
        )
        app.session_state.review_complete = True
        app.session_state.ui_step = 4
        app.run()
        self.assertEqual(len(app.exception), 0)
        self.assertIn(
            "No válidos",
            [option for widget in app.multiselect for option in widget.options],
        )

    def test_final_report_offers_coa_rename_section(self):
        app = self._app([_row("Solved")])
        app.session_state.results = pd.DataFrame(
            [_row("Solved")], columns=RESULT_COLUMNS
        )
        app.session_state.review_complete = True
        app.session_state.ui_step = 4
        app.run()
        self.assertEqual(len(app.exception), 0)
        self.assertIn(
            "**Renombrar COA / COQ individuales**",
            [block.value for block in app.markdown],
        )


class RenamedFilenameTests(unittest.TestCase):
    def test_coa_suffix(self):
        import app as app_module

        self.assertEqual(
            app_module._renamed_pdf_filename(["1042"], "COA"), "1042 COA.pdf"
        )
        self.assertEqual(
            app_module._renamed_pdf_filename(["1042"], "BOL COA"),
            "1042 BOL COA.pdf",
        )


class WizardAppTests(unittest.TestCase):
    def test_tracking_log_is_required_before_bol_step(self):
        app = AppTest.from_file("app.py", default_timeout=30)
        app.run()
        step_buttons = {button.label: button for button in app.button}
        self.assertIn("1. Tracking Log", step_buttons)
        self.assertTrue(step_buttons["2. BOLs"].disabled)
        self.assertIn(
            "Carga el Tracking Log para habilitar los siguientes pasos.",
            [info.value for info in app.info],
        )


if __name__ == "__main__":
    unittest.main()
