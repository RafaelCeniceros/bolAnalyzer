from __future__ import annotations

import unittest

import pandas as pd

from src.coa_matching import (
    AMBIGUOUS,
    MATCHED,
    UNMATCHED,
    eligible_targets,
    match_coa,
    railcar_candidates,
    unique_zip_names,
)

COQ_TEXT = """Certificate of Quality
Container ID: \tTILX110609
Seal No.: \t393931;393932
Material Description: \tHighStrength Sodium Hypochlorite Bulk
"""


def _results(rows: list[dict]) -> pd.DataFrame:
    base = {
        "Entry #": "",
        "Tracking Status": "",
        "Railcar ID": "",
        "Railcar Number": "",
        "Seal Numbers": "",
    }
    return pd.DataFrame([{**base, **row} for row in rows])


class RailcarCandidateTests(unittest.TestCase):
    def test_container_id_compact(self):
        self.assertIn(("TILX", "110609"), railcar_candidates(COQ_TEXT))

    def test_spaced_and_dashed_forms(self):
        self.assertEqual(railcar_candidates("Car: GATX 70811"), [("GATX", "70811")])
        self.assertEqual(railcar_candidates("Car: GATX-70811"), [("GATX", "70811")])


class EligibleTargetTests(unittest.TestCase):
    def test_only_solved_and_new_with_entry(self):
        results = _results(
            [
                {"Entry #": "100", "Tracking Status": "Solved", "Railcar ID": "TILX", "Railcar Number": "110609"},
                {"Entry #": "101", "Tracking Status": "New", "Railcar ID": "GATX", "Railcar Number": "70811"},
                {"Entry #": "90", "Tracking Status": "Duplicate", "Railcar ID": "UTLX", "Railcar Number": "1"},
                {"Entry #": "", "Tracking Status": "Invalid", "Railcar ID": "UTLX", "Railcar Number": "2"},
                {"Entry #": "80", "Tracking Status": "Still Missing", "Railcar ID": "UTLX", "Railcar Number": "3"},
            ]
        )
        self.assertEqual([t.entry for t in eligible_targets(results)], ["100", "101"])


class MatchCoaTests(unittest.TestCase):
    def test_matches_solved_row_by_container_id(self):
        targets = eligible_targets(
            _results(
                [
                    {"Entry #": "100", "Tracking Status": "Solved", "Railcar ID": "TILX", "Railcar Number": "110609"},
                    {"Entry #": "90", "Tracking Status": "Duplicate", "Railcar ID": "TILX", "Railcar Number": "110609"},
                ]
            )
        )
        result = match_coa(COQ_TEXT, targets)
        self.assertEqual(result.status, MATCHED)
        self.assertEqual(result.targets[0].entry, "100")

    def test_seals_break_tie_between_same_railcar(self):
        targets = eligible_targets(
            _results(
                [
                    {"Entry #": "100", "Tracking Status": "Solved", "Railcar ID": "TILX", "Railcar Number": "110609", "Seal Numbers": "111, 112"},
                    {"Entry #": "101", "Tracking Status": "New", "Railcar ID": "TILX", "Railcar Number": "110609", "Seal Numbers": "393931, 393932"},
                ]
            )
        )
        result = match_coa(COQ_TEXT, targets)
        self.assertEqual(result.status, MATCHED)
        self.assertEqual(result.targets[0].entry, "101")

    def test_same_railcar_without_seal_evidence_is_ambiguous(self):
        targets = eligible_targets(
            _results(
                [
                    {"Entry #": "100", "Tracking Status": "Solved", "Railcar ID": "TILX", "Railcar Number": "110609"},
                    {"Entry #": "101", "Tracking Status": "New", "Railcar ID": "TILX", "Railcar Number": "110609"},
                ]
            )
        )
        self.assertEqual(match_coa(COQ_TEXT, targets).status, AMBIGUOUS)

    def test_unmatched_when_railcar_not_in_results(self):
        targets = eligible_targets(
            _results(
                [{"Entry #": "101", "Tracking Status": "New", "Railcar ID": "GATX", "Railcar Number": "70811"}]
            )
        )
        result = match_coa(COQ_TEXT, targets)
        self.assertEqual(result.status, UNMATCHED)
        self.assertEqual(result.targets, ())


class ZipNameTests(unittest.TestCase):
    def test_repeated_names_get_suffix(self):
        self.assertEqual(
            unique_zip_names(["100 COA.pdf", "100 COA.pdf", "101 COA.pdf"]),
            ["100 COA.pdf", "100 COA (2).pdf", "101 COA.pdf"],
        )


if __name__ == "__main__":
    unittest.main()
