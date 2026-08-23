from __future__ import annotations

import unittest

import pandas as pd

from src.catalog import add_catalog_record, catalog_from_tracking_reference


class TrackingCatalogTests(unittest.TestCase):
    def test_builds_unique_clean_pairs_and_excludes_question_marks(self):
        reference = pd.DataFrame(
            [
                {"Railcar Supplier": " CMJ ", "Commodity": " LUBE   MIX "},
                {"Railcar Supplier": "cmj", "Commodity": "lube mix"},
                {"Railcar Supplier": "CMJ", "Commodity": "LUBEOIL?"},
                {"Railcar Supplier": "PILOT", "Commodity": "B99"},
                {"Railcar Supplier": "", "Commodity": "OTHER"},
                {"Railcar Supplier": "nan", "Commodity": "nan"},
            ]
        )

        catalog = catalog_from_tracking_reference(reference)

        self.assertEqual(
            catalog.to_dict(orient="records"),
            [
                {"Supplier": "CMJ", "Commodity": "LUBE MIX", "Shipper": ""},
                {"Supplier": "PILOT", "Commodity": "B99", "Shipper": ""},
            ],
        )

    def test_requires_tracking_columns(self):
        with self.assertRaises(ValueError):
            catalog_from_tracking_reference(pd.DataFrame({"Supplier": ["CMJ"]}))

    def test_question_mark_cannot_be_added_to_active_catalog(self):
        with self.assertRaises(ValueError):
            add_catalog_record(None, "CMJ", "LUBEOIL?")


if __name__ == "__main__":
    unittest.main()
