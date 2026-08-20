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
    order_index,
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
        rows = [_row(1000, "GATX", "70811", commodity="US-EXP 1520?")]
        log = load_tracking_log(_make_tracking_log(rows))
        results = pd.DataFrame([_result_row("GATX", "70811")])
        counter = EntryCounter(log.max_entry)

        classified = classify_results(results, log, pdf_text="", counter=counter)

        self.assertEqual(classified.loc[0, "Tracking Status"], "Solved")
        self.assertEqual(classified.loc[0, "Entry #"], "1000")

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
