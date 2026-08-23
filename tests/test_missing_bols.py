from __future__ import annotations

import io
import unittest
from datetime import date, timedelta

import pandas as pd

from src.missing_bols import (
    EntryCounter,
    augment_with_still_missing,
    classify_results,
    load_tracking_log,
    load_tracking_log_from_paste,
    order_index,
    reclassify_session,
)

TRACKING_COLUMNS = [
    "Entry #",
    "Railcar  ID",
    "Railcar #",
    "Railcar Supplier",
    "Commodity",
    "Supplier's  PO/BOL",
    "Shipped QTY (or Empty's Tare)",
    "Seals From Inbound BOL",
    "Listed Shipper",
    "Waybill",
    "Shipped (or BOL created)",
    "Orig ETA (LAST TRACED)",
    "Activity Report Status",
]


def _make_tracking_log(rows: list[dict]) -> io.BytesIO:
    df = pd.DataFrame(rows, columns=TRACKING_COLUMNS)
    buffer = io.BytesIO()
    df.to_excel(buffer, index=False, engine="openpyxl")
    buffer.seek(0)
    buffer.name = "tracking_log.xlsx"
    return buffer


AP_COLUMNS = [c for c in TRACKING_COLUMNS if c != "Activity Report Status"]


def _paste_ap_bk(rows: list[dict]) -> tuple[str, str]:
    df = pd.DataFrame(rows, columns=TRACKING_COLUMNS)
    ap_tsv = df[AP_COLUMNS].to_csv(index=False, sep="\t")
    bk_tsv = df[["Activity Report Status"]].to_csv(index=False, sep="\t")
    return ap_tsv, bk_tsv


def _row(
    entry: int,
    car_id: str,
    number: str,
    supplier: str = "ARRMAZ",
    commodity: str = "US-EXP 1520?",
    po_bol: str = "1000001",
    seals: str = "S1,S2,S3",
    shipped_date: object = "1/1/25",
    status: str = "15 Day ETA",
) -> dict:
    return {
        "Entry #": entry,
        "Railcar  ID": car_id,
        "Railcar #": number,
        "Railcar Supplier": supplier,
        "Commodity": commodity,
        "Supplier's  PO/BOL": po_bol,
        "Shipped QTY (or Empty's Tare)": 100000,
        "Seals From Inbound BOL": seals,
        "Listed Shipper": "Some Shipper",
        "Waybill": 123,
        "Shipped (or BOL created)": shipped_date,
        "Orig ETA (LAST TRACED)": "1/10/25",
        "Activity Report Status": status,
    }


class TrackingLogFilterTests(unittest.TestCase):
    def test_filters_brenntag_non_question_mark_and_diverted_duplicate(self):
        rows = [
            _row(100, "GATX", "111", supplier="BRENNTAG", commodity="ACID?"),
            _row(101, "UTLX", "222", commodity="ACRONAL 4671"),  # no "?"
            _row(102, "OLNX", "333", status="Diverted"),
            _row(103, "PLTX", "444", status="Duplicate"),
            _row(104, "CMJX", "555", status="15 Day ETA"),
        ]
        log = load_tracking_log(_make_tracking_log(rows))

        self.assertEqual(len(log.reference), 5)
        self.assertEqual(list(log.missing["Entry #"]), ["104"])

    def test_missing_sorted_ascending_by_entry(self):
        rows = [
            _row(300, "GATX", "111"),
            _row(100, "UTLX", "222"),
            _row(200, "OLNX", "333"),
        ]
        log = load_tracking_log(_make_tracking_log(rows))
        self.assertEqual(list(log.missing["Entry #"]), ["100", "200", "300"])

    def test_max_entry_uses_full_reference_including_filtered_rows(self):
        rows = [
            _row(500, "GATX", "111", supplier="BRENNTAG"),
            _row(200, "UTLX", "222"),
        ]
        log = load_tracking_log(_make_tracking_log(rows))
        self.assertEqual(log.max_entry, 500.0)

    def test_missing_report_keeps_all_original_columns_except_status(self):
        rows = [
            _row(100, "GATX", "111", commodity="ACID?"),
            _row(101, "UTLX", "222", commodity="ACRONAL 4671"),  # excluded, no "?"
        ]
        log = load_tracking_log(_make_tracking_log(rows))

        self.assertEqual(len(log.missing_report), 1)
        self.assertNotIn("Activity Report Status", log.missing_report.columns)
        self.assertEqual(log.missing_report.iloc[0]["Entry #"], 100)
        self.assertEqual(list(log.missing.index), list(range(len(log.missing))))


class TrackingLogPasteTests(unittest.TestCase):
    def test_two_step_paste_matches_excel_filters(self):
        rows = [
            _row(100, "GATX", "111", supplier="BRENNTAG", commodity="ACID?"),
            _row(101, "UTLX", "222", commodity="ACRONAL 4671"),
            _row(102, "OLNX", "333", status="Diverted"),
            _row(103, "PLTX", "444", status="Duplicate"),
            _row(104, "CMJX", "555", status="15 Day ETA"),
        ]
        ap_tsv, bk_tsv = _paste_ap_bk(rows)
        log = load_tracking_log_from_paste(ap_tsv, bk_tsv)
        self.assertEqual(len(log.reference), 5)
        self.assertEqual(list(log.missing["Entry #"]), ["104"])

    def test_bk_without_status_header_still_works(self):
        rows = [_row(200, "GATX", "111")]
        ap_tsv, _ = _paste_ap_bk(rows)
        bk_tsv = "BK\n15 Day ETA\n"
        log = load_tracking_log_from_paste(ap_tsv, bk_tsv)
        self.assertEqual(list(log.missing["Entry #"]), ["200"])

    def test_row_count_mismatch_raises(self):
        rows = [_row(100, "GATX", "111"), _row(101, "UTLX", "222")]
        ap_tsv, _ = _paste_ap_bk(rows)
        bk_tsv = "Activity Report Status\n15 Day ETA\n"
        with self.assertRaises(ValueError) as ctx:
            load_tracking_log_from_paste(ap_tsv, bk_tsv)
        self.assertIn("mismo número de filas", str(ctx.exception))

    def test_bk_must_be_single_column(self):
        rows = [_row(100, "GATX", "111")]
        ap_tsv, _ = _paste_ap_bk(rows)
        bk_tsv = "Activity Report Status\tExtra\n15 Day ETA\tx\n"
        with self.assertRaises(ValueError) as ctx:
            load_tracking_log_from_paste(ap_tsv, bk_tsv)
        self.assertIn("una sola columna", str(ctx.exception))

    def test_empty_paste_raises(self):
        with self.assertRaises(ValueError):
            load_tracking_log_from_paste("", "Activity Report Status\nOK\n")
        with self.assertRaises(ValueError):
            load_tracking_log_from_paste(
                "Entry #\tRailcar  ID\n1\tGATX\n", ""
            )


def _result_row(car_id: str, number: str, supplier_bol: str = "", seals: str = "") -> pd.Series:
    return pd.Series(
        {
            "Railcar ID": car_id,
            "Railcar Number": number,
            "Supplier's BOL": supplier_bol,
            "Seal Numbers": seals,
            "Notes": "",
        }
    )


class ClassifyResultsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.counter_start = 1000

    def test_matches_missing_bol_by_id_and_number(self):
        rows = [
            _row(
                1000,
                "GATX",
                "70811",
                supplier="CMJ",
                commodity="LUBEOIL?",
            )
        ]
        log = load_tracking_log(_make_tracking_log(rows))
        result = _result_row("GATX", "70811")
        result["Railcar Supplier"] = "LLM SUPPLIER"
        result["Commodity"] = "LLM COMMODITY"
        results = pd.DataFrame([result])
        counter = EntryCounter(log.max_entry)

        classified = classify_results(results, log, pdf_text="", counter=counter)

        self.assertEqual(classified.loc[0, "Tracking Status"], "Solved")
        self.assertEqual(classified.loc[0, "Entry #"], "1000")
        self.assertEqual(classified.loc[0, "Railcar Supplier"], "CMJ")
        self.assertEqual(classified.loc[0, "Commodity"], "LUBEOIL?")


class SessionReclassificationTests(unittest.TestCase):
    def _frame(self, rows: list[dict]) -> pd.DataFrame:
        defaults = {
            "Entry #": "",
            "Tracking Status": "New",
            "Railcar Supplier": "PILOT",
            "Commodity": "B99",
            "Supplier's BOL": "",
            "Seal Numbers": "",
            "Duplicate Reason": "",
            "Notes": "",
            "_Invalid BOL": False,
            "_Match Fingerprint": "",
        }
        return pd.DataFrame([{**defaults, **row} for row in rows])

    def test_first_session_row_solves_missing_and_second_is_duplicate(self):
        log = load_tracking_log(
            _make_tracking_log(
                [_row(1000, "GATX", "70811", po_bol="TRACK-OLD", seals="OLD")]
            )
        )
        frame = self._frame(
            [
                {
                    "Railcar ID": "GATX",
                    "Railcar Number": "70811",
                    "Supplier's BOL": "SESSION-1",
                    "Seal Numbers": "73335-73338",
                    "_Row ID": "pdf:0",
                },
                {
                    "Railcar ID": "GATX",
                    "Railcar Number": "70811",
                    "Supplier's BOL": "SESSION-1",
                    "Seal Numbers": "73336",
                    "_Row ID": "pdf:1",
                },
            ]
        )
        result = reclassify_session(
            [{"source_file": "pdf", "pdf_text": ""}], {"pdf": frame}, log
        )["pdf"]
        self.assertEqual(list(result["Tracking Status"]), ["Solved", "Duplicate"])
        self.assertIn("sesión", result.at[1, "Duplicate Reason"])
        self.assertTrue(result.at[1, "_Match Fingerprint"])
        english = reclassify_session(
            [{"source_file": "pdf", "pdf_text": ""}],
            {"pdf": frame},
            log,
            language="en",
        )["pdf"]
        self.assertIn("session", english.at[1, "Duplicate Reason"])
        self.assertNotIn("sesión", english.at[1, "Duplicate Reason"])
        result.at[0, "Commodity"] = "CLEAN LUBEOIL"
        rerun = reclassify_session(
            [{"source_file": "pdf", "pdf_text": ""}], {"pdf": result}, log
        )["pdf"]
        self.assertEqual(rerun.at[0, "Commodity"], "CLEAN LUBEOIL")

    def test_seal_range_matches_individual_seal(self):
        log = load_tracking_log(
            _make_tracking_log(
                [
                    _row(
                        1000,
                        "GATX",
                        "70811",
                        commodity="B99",
                        po_bol="OTHER",
                        seals="73335-73338",
                        status="Pulled",
                    )
                ]
            )
        )
        frame = self._frame(
            [
                {
                    "Railcar ID": "GATX",
                    "Railcar Number": "70811",
                    "Supplier's BOL": "NEW",
                    "Seal Numbers": "73336",
                    "_Row ID": "pdf:0",
                }
            ]
        )
        result = reclassify_session(
            [{"source_file": "pdf", "pdf_text": ""}], {"pdf": frame}, log
        )["pdf"]
        self.assertEqual(result.at[0, "Tracking Status"], "Duplicate")
        self.assertIn("Seals", result.at[0, "Duplicate Reason"])

    def test_false_positive_override_is_match_specific_and_resequences_new(self):
        log = load_tracking_log(
            _make_tracking_log(
                [
                    _row(
                        1000,
                        "GATX",
                        "70811",
                        commodity="B99",
                        po_bol="MATCH-A",
                        status="Pulled",
                    )
                ]
            )
        )
        frame = self._frame(
            [
                {
                    "Railcar ID": "GATX",
                    "Railcar Number": "70811",
                    "Supplier's BOL": "MATCH-A",
                    "_Row ID": "pdf:0",
                },
                {
                    "Railcar ID": "UTLX",
                    "Railcar Number": "1",
                    "Supplier's BOL": "NEW-B",
                    "_Row ID": "pdf:1",
                },
            ]
        )
        items = [{"source_file": "pdf", "pdf_text": ""}]
        first = reclassify_session(items, {"pdf": frame}, log)["pdf"]
        fingerprint = first.at[0, "_Match Fingerprint"]
        overridden = reclassify_session(
            items, {"pdf": first}, log, {fingerprint}
        )["pdf"]
        self.assertEqual(list(overridden["Tracking Status"]), ["New", "New"])
        self.assertEqual(list(overridden["Entry #"]), ["1001", "1002"])

        overridden.at[0, "Seal Numbers"] = "CHANGED"
        changed = reclassify_session(
            items, {"pdf": overridden}, log, {fingerprint}
        )["pdf"]
        self.assertEqual(changed.at[0, "Tracking Status"], "Duplicate")
        self.assertNotEqual(changed.at[0, "_Match Fingerprint"], fingerprint)

    def test_invalid_row_does_not_consume_entry(self):
        log = load_tracking_log(
            _make_tracking_log(
                [_row(1000, "GATX", "1", commodity="B99", status="Pulled")]
            )
        )
        frame = self._frame(
            [
                {
                    "Tracking Status": "Invalid",
                    "_Invalid BOL": True,
                    "_Row ID": "pdf:0",
                },
                {
                    "Railcar ID": "UTLX",
                    "Railcar Number": "2",
                    "Supplier's BOL": "NEW",
                    "_Row ID": "pdf:1",
                },
            ]
        )
        result = reclassify_session(
            [{"source_file": "pdf", "pdf_text": ""}], {"pdf": frame}, log
        )["pdf"]
        self.assertEqual(result.at[0, "Entry #"], "")
        self.assertEqual(result.at[1, "Entry #"], "1001")

    def test_duplicate_detected_via_matching_po_bol(self):
        rows = [
            _row(
                1000, "GATX", "70811", commodity="ARMOR PLUS", po_bol="PO-998877",
                status="Pulled",
            )
        ]
        log = load_tracking_log(_make_tracking_log(rows))
        results = pd.DataFrame([_result_row("GATX", "70811", supplier_bol="PO-998877")])
        counter = EntryCounter(log.max_entry)

        classified = classify_results(results, log, pdf_text="", counter=counter)

        self.assertEqual(classified.loc[0, "Tracking Status"], "Duplicate")
        self.assertEqual(classified.loc[0, "Entry #"], "1000")
        self.assertIn("PO/BOL", str(classified.loc[0, "Duplicate Reason"]))
        self.assertIn("Entry #1000", str(classified.loc[0, "Duplicate Reason"]))

    def test_duplicate_detected_via_seal_overlap(self):
        rows = [
            _row(
                1000, "GATX", "70811", commodity="ARMOR PLUS", seals="A111,A222,A333",
                status="Pulled",
            )
        ]
        log = load_tracking_log(_make_tracking_log(rows))
        results = pd.DataFrame(
            [_result_row("GATX", "70811", seals="A222,A999")]
        )
        counter = EntryCounter(log.max_entry)

        classified = classify_results(results, log, pdf_text="", counter=counter)

        self.assertEqual(classified.loc[0, "Tracking Status"], "Duplicate")

    def test_duplicate_detected_via_recent_date_mentioned_in_pdf(self):
        recent_date = date.today() - timedelta(days=3)
        rows = [
            _row(
                1000, "GATX", "70811", commodity="ARMOR PLUS",
                shipped_date=recent_date,
                status="Pulled",
            )
        ]
        log = load_tracking_log(_make_tracking_log(rows))
        results = pd.DataFrame([_result_row("GATX", "70811")])
        counter = EntryCounter(log.max_entry)
        pdf_text = f"Some BOL text mentioning date {recent_date.month}/{recent_date.day}/{recent_date.year % 100:02d}"

        classified = classify_results(results, log, pdf_text=pdf_text, counter=counter)

        self.assertEqual(classified.loc[0, "Tracking Status"], "Duplicate")

    def test_old_date_match_alone_is_not_a_duplicate(self):
        rows = [
            _row(
                1000, "GATX", "70811", commodity="ARMOR PLUS",
                shipped_date="1/1/20", status="Pulled",
            )
        ]
        log = load_tracking_log(_make_tracking_log(rows))
        results = pd.DataFrame([_result_row("GATX", "70811")])
        counter = EntryCounter(log.max_entry)

        classified = classify_results(
            results, log, pdf_text="mentions 1/1/20 somewhere", counter=counter
        )

        self.assertEqual(classified.loc[0, "Tracking Status"], "New")

    def test_new_bol_gets_sequential_entry_numbers(self):
        rows = [_row(1000, "GATX", "70811", commodity="ARMOR PLUS", status="Pulled")]
        log = load_tracking_log(_make_tracking_log(rows))
        results = pd.DataFrame(
            [
                _result_row("UTLX", "999999"),
                _result_row("OLNX", "888888"),
            ]
        )
        counter = EntryCounter(log.max_entry)

        classified = classify_results(results, log, pdf_text="", counter=counter)

        self.assertEqual(list(classified["Tracking Status"]), ["New", "New"])
        self.assertEqual(list(classified["Entry #"]), ["1001", "1002"])

    def test_no_tracking_log_leaves_entry_and_status_blank(self):
        results = pd.DataFrame([_result_row("GATX", "70811")])
        counter = EntryCounter(0)

        classified = classify_results(results, None, pdf_text="", counter=counter)

        self.assertEqual(classified.loc[0, "Entry #"], "")
        self.assertEqual(classified.loc[0, "Tracking Status"], "")


class AugmentWithStillMissingTests(unittest.TestCase):
    def test_unsolved_missing_entries_are_appended_as_still_missing(self):
        rows = [
            _row(100, "GATX", "111", commodity="ACID?"),
            _row(101, "UTLX", "222", commodity="ACRONAL 4671?"),
        ]
        log = load_tracking_log(_make_tracking_log(rows))
        counter = EntryCounter(log.max_entry)

        # Only the GATX/111 entry gets solved by an uploaded PDF this session.
        results = classify_results(
            pd.DataFrame([_result_row("GATX", "111")]), log, pdf_text="", counter=counter
        )

        augmented = augment_with_still_missing(results, log)

        self.assertEqual(len(augmented), 2)
        still_missing = augmented[augmented["Tracking Status"] == "Still Missing"]
        self.assertEqual(list(still_missing["Entry #"]), ["101"])
        self.assertIn("Aún no", str(still_missing.iloc[0]["Notes"]))
        english = augment_with_still_missing(results, log, language="en")
        still_en = english[english["Tracking Status"] == "Still Missing"]
        self.assertIn("No BOL has been found", str(still_en.iloc[0]["Notes"]))
        solved = augmented[augmented["Tracking Status"] == "Solved"]
        self.assertEqual(list(solved["Entry #"]), ["100"])

    def test_no_tracking_log_returns_results_unchanged(self):
        results = pd.DataFrame([_result_row("GATX", "111")])
        augmented = augment_with_still_missing(results, None)
        self.assertEqual(len(augmented), 1)

    def test_all_missing_entries_solved_adds_nothing(self):
        rows = [_row(100, "GATX", "111", commodity="ACID?")]
        log = load_tracking_log(_make_tracking_log(rows))
        counter = EntryCounter(log.max_entry)
        results = classify_results(
            pd.DataFrame([_result_row("GATX", "111")]), log, pdf_text="", counter=counter
        )

        augmented = augment_with_still_missing(results, log)

        self.assertEqual(len(augmented), 1)


class OrderIndexTests(unittest.TestCase):
    def _sample_results(self) -> pd.DataFrame:
        return pd.DataFrame(
            [
                {"Entry #": "300", "Tracking Status": "Duplicate", "_Upload Order": 2},
                {"Entry #": "100", "Tracking Status": "Still Missing", "_Upload Order": -1},
                {"Entry #": "200", "Tracking Status": "New", "_Upload Order": 0},
                {"Entry #": "150", "Tracking Status": "Solved", "_Upload Order": 1},
            ]
        )

    def test_status_order_groups_missing_then_new_then_duplicate(self):
        results = self._sample_results()
        order = order_index(results, "status")
        statuses = list(results.loc[order, "Tracking Status"])
        # Missing-derived rows (Still Missing/Solved) come first sorted by Entry #,
        # then New, then Duplicate last.
        self.assertEqual(statuses, ["Still Missing", "Solved", "New", "Duplicate"])

    def test_upload_order_mode_sorts_by_upload_sequence(self):
        results = self._sample_results()
        order = order_index(results, "upload")
        self.assertEqual(
            list(results.loc[order, "_Upload Order"]), [-1, 0, 1, 2]
        )

    def test_entry_order_mode_sorts_numerically(self):
        results = self._sample_results()
        order = order_index(results, "entry")
        self.assertEqual(list(results.loc[order, "Entry #"]), ["100", "150", "200", "300"])


if __name__ == "__main__":
    unittest.main()
