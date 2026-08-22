"""Tests for NET quantity normalization and optional Shipper catalog rules."""

from __future__ import annotations

import unittest

import pandas as pd

from src.bol_analyzer import (
    DEP_SHIPPER_CHOICE,
    RESULT_COLUMNS,
    _quantity_options,
    _normalize_quantity,
    _parse_quantity_number,
    _validate_row,
    file_dependencies,
)
from src.catalog import add_catalog_record, shippers_for_supplier_commodity


class QuantityNormalizeTests(unittest.TestCase):
    def test_quantity_candidates_prefer_lb_and_keep_gal(self):
        item = {
            "shipped_qty_net": "21450",
            "quantity_candidates": [
                {"value": "21450", "unit": "GAL", "label": "NET VOLUME"},
                {"value": "178000.9", "unit": "LB", "label": "NET WEIGHT"},
            ],
        }
        options, choice_required = _quantity_options(item, "")
        self.assertTrue(choice_required)
        self.assertEqual([option["unit"] for option in options], ["LB", "GAL"])
        self.assertEqual(options[0]["value"], "178,000")

    def test_parse_truncates_us_decimal(self):
        self.assertEqual(_parse_quantity_number("178,000.56"), 178000)
        self.assertEqual(_parse_quantity_number("178000.56"), 178000)

    def test_parse_strips_unit_tokens(self):
        self.assertEqual(_parse_quantity_number("180,610 LBS"), 180610)
        self.assertEqual(_parse_quantity_number("180610 LB"), 180610)

    def test_parse_european_thousands_dot(self):
        self.assertEqual(_parse_quantity_number("178.000,56"), 178000)

    def test_normalize_stores_integer_without_unit(self):
        item = {"shipped_qty_net": "178,000.56 LB", "notes": ""}
        _normalize_quantity(item, pdf_text="NET 178,000.56 LB")
        self.assertEqual(item["shipped_qty_net"], "178,000")
        self.assertEqual(item["quantity_alert"], "")

    def test_normalize_alerts_when_no_preferred_unit(self):
        item = {"shipped_qty_net": "178000", "notes": ""}
        _normalize_quantity(item, pdf_text="no units here")
        self.assertEqual(item["shipped_qty_net"], "178,000")
        self.assertIn("ALERTA", item["quantity_alert"])

    def test_ocr_odd_mixed_separators_repairs_thousands(self):
        # 178,00.56 is a broken 178,000.56 — not 17,800
        self.assertEqual(_parse_quantity_number("178,00.56"), 178000)

    def test_trailing_cents_are_not_thousands(self):
        self.assertEqual(_parse_quantity_number("178000.00"), 178000)
        self.assertEqual(_parse_quantity_number("178,000.00"), 178000)
        self.assertEqual(_parse_quantity_number("178.000,00"), 178000)
        self.assertEqual(_parse_quantity_number("178,000,00"), 178000)
        self.assertEqual(_parse_quantity_number("178.000.00"), 178000)
        self.assertEqual(_parse_quantity_number("178000,00 LB"), 178000)

    def test_gallon_cents_and_range(self):
        self.assertEqual(_parse_quantity_number("21450.00 GAL"), 21450)
        self.assertEqual(_parse_quantity_number("21,450.00 GAL"), 21450)
        self.assertEqual(_parse_quantity_number("21,450,00 GAL"), 21450)
        self.assertEqual(_parse_quantity_number("21.450,00 GAL"), 21450)
        # Trailing ,000 is cents padding, not 24,645,000 gallons
        self.assertEqual(_parse_quantity_number("24645,000 GAL"), 24645)
        self.assertEqual(_parse_quantity_number("24645.000 GAL"), 24645)

    def test_lb_dot_thousands_stays_in_range(self):
        self.assertEqual(_parse_quantity_number("178.000 LB"), 178000)
        self.assertEqual(_parse_quantity_number("180.610 LBS"), 180610)


class ShipperOptionalTests(unittest.TestCase):
    def test_add_catalog_record_allows_empty_shipper(self):
        df = add_catalog_record(None, "PILOT", "PILOT B99", "")
        self.assertEqual(len(df), 1)
        self.assertEqual(df.iloc[0]["Shipper"], "")

    def test_add_catalog_record_requires_supplier_commodity(self):
        with self.assertRaises(ValueError):
            add_catalog_record(None, "PILOT", "", "SHIPPER")

    def test_shippers_for_supplier_commodity(self):
        catalog = pd.DataFrame(
            [
                {"Supplier": "PILOT", "Commodity": "B99", "Shipper": "A"},
                {"Supplier": "PILOT", "Commodity": "B99", "Shipper": "B"},
                {"Supplier": "PILOT", "Commodity": "OTHER", "Shipper": "C"},
            ]
        )
        self.assertEqual(
            shippers_for_supplier_commodity(catalog, "PILOT", "B99"), ["A", "B"]
        )

    def test_validate_auto_fills_single_shipper(self):
        catalog = pd.DataFrame(
            [{"Supplier": "PILOT", "Commodity": "B99", "Shipper": "ONLY"}]
        )
        row = {
            "railcar_supplier": "PILOT",
            "commodity": "B99",
            "shipper": "",
            "match_status": "unmatched",
            "notes": "",
        }
        out = _validate_row(row, catalog)
        self.assertEqual(out["match_status"], "matched")
        self.assertEqual(out["shipper"], "ONLY")
        self.assertFalse(out["shipper_choice_required"])

    def test_validate_requires_choice_when_multiple_shippers(self):
        catalog = pd.DataFrame(
            [
                {"Supplier": "PILOT", "Commodity": "B99", "Shipper": "A"},
                {"Supplier": "PILOT", "Commodity": "B99", "Shipper": "B"},
            ]
        )
        row = {
            "railcar_supplier": "PILOT",
            "commodity": "B99",
            "shipper": "",
            "match_status": "unmatched",
            "notes": "",
        }
        out = _validate_row(row, catalog)
        self.assertEqual(out["match_status"], "matched")
        self.assertTrue(out["shipper_choice_required"])

    def test_file_dependencies_includes_shipper_choice(self):
        deps = file_dependencies(
            {
                "Match Status": "matched",
                "_BOL Choice Required": False,
                "_Shipper Choice Required": True,
                "Quantity Alert": "",
                "Railcar ID": "GATX",
                "Railcar Number": "12345",
                "Notes": "",
                "Tracking Status": "Solved",
                "Supplier's BOL": "X",
            }
        )
        self.assertIn(DEP_SHIPPER_CHOICE, deps)

    def test_wrong_shipper_does_not_unmatch_when_commodity_ok(self):
        catalog = pd.DataFrame(
            [{"Supplier": "PILOT", "Commodity": "B99", "Shipper": "A"}]
        )
        row = {
            "railcar_supplier": "PILOT",
            "commodity": "B99",
            "shipper": "UNKNOWN",
            "match_status": "unmatched",
            "notes": "",
        }
        out = _validate_row(row, catalog)
        self.assertEqual(out["match_status"], "matched")
        self.assertEqual(out["shipper"], "A")  # auto-filled single option


class ResultColumnsTests(unittest.TestCase):
    def test_user_columns_have_requested_order(self):
        self.assertEqual(
            RESULT_COLUMNS[:15],
            [
                "Tracking Status",
                "Entry #",
                "Railcar ID",
                "Railcar Number",
                "Railcar Supplier",
                "Commodity",
                "Supplier's BOL",
                "Shipped QTY (NET)",
                "Seal Numbers",
                "Shipper",
                "Match Status",
                "Quantity Alert",
                "Duplicate Reason",
                "Notes",
                "Source File",
            ],
        )
        self.assertEqual(
            RESULT_COLUMNS[15:],
            [
                "_BOL Options",
                "_BOL Choice Required",
                "_Quantity Options",
                "_Quantity Choice Required",
                "_Shipper Choice Required",
                "_Invalid BOL",
                "_Row ID",
                "_Match Fingerprint",
                "_Upload Order",
            ],
        )


if __name__ == "__main__":
    unittest.main()
