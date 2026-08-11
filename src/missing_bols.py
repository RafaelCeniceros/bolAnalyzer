"""Optional matching against a Missing BOL workbook."""

from __future__ import annotations

import re
from pathlib import Path
from typing import BinaryIO

import pandas as pd

MISSING_COLUMNS = {
    "Entry #": "Entry #",
    "Railcar  ID": "Railcar ID",
    "Railcar ID": "Railcar ID",
    "Railcar #": "Railcar Number",
}


def _clean_id(value: object) -> str:
    return re.sub(r"[^A-Z]", "", str(value).upper())[:4]


def _clean_number(value: object) -> str:
    text = str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    digits = re.sub(r"\D", "", text)
    return digits.lstrip("0") or ("0" if digits else "")


def load_missing_bols(source: str | Path | BinaryIO) -> pd.DataFrame:
    df = pd.read_excel(source, sheet_name=0, engine="openpyxl", dtype=str)
    df = df.rename(columns={c: MISSING_COLUMNS.get(str(c).strip(), str(c).strip()) for c in df.columns})
    required = ["Entry #", "Railcar ID", "Railcar Number"]
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise ValueError(f"Faltan columnas en Missing BOLs: {missing}")
    result = df[required].copy()
    result["Railcar ID"] = result["Railcar ID"].map(_clean_id)
    result["_number_key"] = result["Railcar Number"].map(_clean_number)
    result = result[(result["Railcar ID"] != "") & (result["_number_key"] != "")]
    return result.drop_duplicates(subset=["Railcar ID", "_number_key"], keep="first")


def apply_entry_matches(results: pd.DataFrame, missing_bols: pd.DataFrame | None) -> pd.DataFrame:
    matched = results.copy()
    if "Entry #" not in matched.columns:
        matched["Entry #"] = ""
    if missing_bols is None or missing_bols.empty:
        return matched

    lookup = {
        (row["Railcar ID"], row["_number_key"]): str(row["Entry #"]).removesuffix(".0")
        for _, row in missing_bols.iterrows()
    }
    matched["Entry #"] = [
        lookup.get((_clean_id(car_id), _clean_number(number)), "")
        for car_id, number in zip(matched["Railcar ID"], matched["Railcar Number"])
    ]
    return matched
