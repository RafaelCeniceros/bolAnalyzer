"""Tracking log parsing: Missing BOL filtering and duplicate/new BOL detection.

The uploaded "Tracking log" workbook drives:

1. A filtered "Missing BOLs" list/report (Railcar Supplier != BRENNTAG,
   Commodity contains "?", status not Diverted/Duplicate, sorted ascending by
   Entry #), keeping every original column except the status column.
2. A full reference of columns A-K (every row, unfiltered) used to detect
   whether a BOL extracted from a PDF is a duplicate of something already in
   the tracking log, or a brand new BOL that needs a new Entry # assigned.
3. A reconciliation view: once PDFs are analyzed, missing-list entries that
   were not matched by any uploaded PDF are re-surfaced as "Still Missing"
   rows alongside the "Solved" / "New" / "Duplicate" results.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import BinaryIO

import pandas as pd

REFERENCE_COLUMNS = [
    "Entry #",
    "Railcar ID",
    "Railcar Number",
    "Railcar Supplier",
    "Commodity",
    "Supplier's PO/BOL",
    "Shipped QTY (or Empty's Tare)",
    "Seals From Inbound BOL",
    "Listed Shipper",
    "Waybill",
    "Shipped (or BOL created)",
]

_HEADER_ALIASES = {
    "entry #": "Entry #",
    "railcar id": "Railcar ID",
    "railcar #": "Railcar Number",
    "railcar number": "Railcar Number",
    "railcar supplier": "Railcar Supplier",
    "commodity": "Commodity",
    "supplier's po/bol": "Supplier's PO/BOL",
    "shipped qty (or empty's tare)": "Shipped QTY (or Empty's Tare)",
    "seals from inbound bol": "Seals From Inbound BOL",
    "listed shipper": "Listed Shipper",
    "waybill": "Waybill",
    "shipped (or bol created)": "Shipped (or BOL created)",
}

_STATUS_HEADER = "activity report status"
_EXCLUDED_STATUSES = {"diverted", "duplicate"}
_EXCLUDED_SUPPLIER = "brenntag"

# Tracking Status values assigned to PDF-extracted / reconciled BOL rows.
STATUS_STILL_MISSING = "Still Missing"
STATUS_SOLVED = "Solved"
STATUS_NEW = "New"
STATUS_DUPLICATE = "Duplicate"
STATUS_TAGS = [STATUS_STILL_MISSING, STATUS_SOLVED, STATUS_NEW, STATUS_DUPLICATE]

# Sort priority used by order_index() for the default "status" order mode:
# Missing-list-derived rows (still missing or solved) first, then New, then
# Duplicate last.
STATUS_GROUP_PRIORITY = {
    STATUS_STILL_MISSING: 0,
    STATUS_SOLVED: 0,
    STATUS_NEW: 1,
    STATUS_DUPLICATE: 2,
}

ORDER_MODES = ["status", "upload", "entry"]


def _normalize_header(value: object) -> str:
    return re.sub(r"\s+", " ", str(value).strip()).casefold()


def _clean_id(value: object) -> str:
    return re.sub(r"[^A-Z]", "", str(value).upper())[:4]


def _clean_number(value: object) -> str:
    text = str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    digits = re.sub(r"\D", "", text)
    return digits.lstrip("0") or ("0" if digits else "")


def _normalize_bol_value(value: object) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def _normalize_seal_tokens(value: object) -> set[str]:
    text = str(value or "")
    tokens = re.split(r"[,\s;/]+", text)
    return {
        cleaned
        for token in tokens
        if (cleaned := re.sub(r"[^A-Z0-9]", "", token.upper()))
    }


def _format_entry(value: object) -> str:
    text = str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    return text


def parse_entry_number(value: object) -> float:
    """Parse an Entry # into a float for sorting; NaN when unparsable."""
    try:
        return float(_format_entry(value))
    except (TypeError, ValueError):
        return float("nan")


def _parse_log_date(value: object) -> date | None:
    if value is None:
        return None
    if isinstance(value, float) and pd.isna(value):
        return None
    if isinstance(value, (datetime, pd.Timestamp)):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text or text.lower() == "nan":
        return None
    parsed = pd.to_datetime(text, errors="coerce")
    if parsed is None or pd.isna(parsed):
        return None
    return parsed.date()


def _date_search_variants(value: date) -> list[str]:
    year_2 = f"{value.year % 100:02d}"
    year_4 = f"{value.year:04d}"
    month = str(value.month)
    day = str(value.day)
    month_p = f"{value.month:02d}"
    day_p = f"{value.day:02d}"
    variants = {
        f"{month}/{day}/{year_2}",
        f"{month_p}/{day_p}/{year_2}",
        f"{month}/{day}/{year_4}",
        f"{month_p}/{day_p}/{year_4}",
        f"{month}-{day}-{year_2}",
        f"{month_p}-{day_p}-{year_2}",
        f"{month}-{day}-{year_4}",
        f"{month_p}-{day_p}-{year_4}",
        value.strftime("%B %d, %Y"),
        value.strftime("%b %d, %Y"),
    }
    return list(variants)


@dataclass
class TrackingLog:
    reference: pd.DataFrame
    missing: pd.DataFrame
    missing_report: pd.DataFrame
    max_entry: float
    missing_lookup: dict[tuple[str, str], pd.Series] = field(default_factory=dict)
    reference_lookup: dict[tuple[str, str], list[pd.Series]] = field(default_factory=dict)


class EntryCounter:
    """Assigns sequential new Entry # values, starting after the tracking log's max."""

    def __init__(self, start: float) -> None:
        self._next = int(start) + 1

    def next(self) -> str:
        value = self._next
        self._next += 1
        return str(value)


def _read_sheet(source: str | Path | BinaryIO) -> pd.DataFrame:
    suffix = Path(str(getattr(source, "name", source))).suffix.lower()
    engine = "xlrd" if suffix == ".xls" else "openpyxl"
    return pd.read_excel(source, sheet_name=0, engine=engine, dtype=object)


def load_tracking_log(source: str | Path | BinaryIO) -> TrackingLog:
    raw = _read_sheet(source)

    canonical_col_for: dict[object, str] = {}
    status_col: object | None = None
    for col in raw.columns:
        key = _normalize_header(col)
        if key in _HEADER_ALIASES:
            canonical_col_for[col] = _HEADER_ALIASES[key]
        elif key == _STATUS_HEADER:
            status_col = col

    if status_col is None and len(raw.columns) > 0:
        status_col = raw.columns[-1]

    missing_columns = [c for c in REFERENCE_COLUMNS if c not in canonical_col_for.values()]
    if missing_columns:
        raise ValueError(f"Faltan columnas en el Tracking Log: {missing_columns}")

    working = pd.DataFrame(index=raw.index)
    for original_col, canonical in canonical_col_for.items():
        working[canonical] = raw[original_col]
    working["Status"] = raw[status_col] if status_col in raw.columns else ""

    working["Entry #"] = working["Entry #"].map(_format_entry)
    working["Railcar ID"] = working["Railcar ID"].astype(str)
    working["Railcar Number"] = working["Railcar Number"].astype(str)
    working["Railcar Supplier"] = working["Railcar Supplier"].astype(str).str.strip()
    working["Commodity"] = working["Commodity"].astype(str)
    working["Supplier's PO/BOL"] = working["Supplier's PO/BOL"].astype(str)
    working["Seals From Inbound BOL"] = working["Seals From Inbound BOL"].astype(str)
    working["_id_key"] = working["Railcar ID"].map(_clean_id)
    working["_number_key"] = working["Railcar Number"].map(_clean_number)
    working["_entry_num"] = working["Entry #"].map(parse_entry_number)
    working["_log_date"] = working["Shipped (or BOL created)"].map(_parse_log_date)

    valid_mask = (working["_id_key"] != "") & (working["_number_key"] != "")

    report_columns = [c for c in raw.columns if c != status_col]
    full_reference_all = raw[report_columns]

    reference = working[valid_mask].reset_index(drop=True)
    full_reference = full_reference_all[valid_mask].reset_index(drop=True)

    supplier_ok = reference["Railcar Supplier"].str.strip().str.casefold() != _EXCLUDED_SUPPLIER
    commodity_ok = reference["Commodity"].str.contains("?", regex=False)
    status_values = reference["Status"].astype(str).str.strip().str.casefold()
    status_ok = ~status_values.isin(_EXCLUDED_STATUSES)
    missing_mask = supplier_ok & commodity_ok & status_ok

    missing = reference[missing_mask].sort_values("_entry_num", kind="stable")
    sort_order = missing.index
    missing = missing.reset_index(drop=True)
    missing_report = full_reference.loc[sort_order].reset_index(drop=True)

    max_entry = reference["_entry_num"].max()
    if pd.isna(max_entry):
        max_entry = 0.0

    missing_lookup: dict[tuple[str, str], pd.Series] = {}
    for _, row in missing.iterrows():
        key = (row["_id_key"], row["_number_key"])
        missing_lookup.setdefault(key, row)

    reference_lookup: dict[tuple[str, str], list[pd.Series]] = {}
    for _, row in reference.iterrows():
        key = (row["_id_key"], row["_number_key"])
        reference_lookup.setdefault(key, []).append(row)

    return TrackingLog(
        reference=reference,
        missing=missing,
        missing_report=missing_report,
        max_entry=float(max_entry),
        missing_lookup=missing_lookup,
        reference_lookup=reference_lookup,
    )


def missing_report_to_excel_bytes(df: pd.DataFrame) -> bytes:
    """Excel export matching the expected Missing BOLs report format."""
    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Missing BOLS")
    return buffer.getvalue()


def missing_report_to_tsv(df: pd.DataFrame) -> str:
    return df.to_csv(index=False, sep="\t")


def _duplicate_match(
    candidate: pd.Series,
    extracted_bol: str,
    extracted_seals: set[str],
    pdf_text: str,
    this_month: tuple[int, int],
    last_month: tuple[int, int],
) -> str:
    candidate_bol = _normalize_bol_value(candidate["Supplier's PO/BOL"])
    if extracted_bol and candidate_bol and (
        extracted_bol == candidate_bol
        or extracted_bol in candidate_bol
        or candidate_bol in extracted_bol
    ):
        return "Supplier's PO/BOL coincide"

    candidate_seals = _normalize_seal_tokens(candidate["Seals From Inbound BOL"])
    if extracted_seals and candidate_seals and (extracted_seals & candidate_seals):
        return "Seals From Inbound BOL coinciden"

    log_date = candidate["_log_date"]
    if log_date is not None and (log_date.year, log_date.month) in (this_month, last_month):
        if any(variant in pdf_text for variant in _date_search_variants(log_date)):
            return f"Fecha {log_date.isoformat()} reciente y mencionada en el PDF"

    return ""


def classify_results(
    results: pd.DataFrame,
    tracking_log: TrackingLog | None,
    pdf_text: str,
    counter: EntryCounter,
) -> pd.DataFrame:
    """Assign Entry # and Tracking Status (Solved / Duplicate / New) per BOL row."""
    classified = results.copy()
    for column in ("Entry #", "Tracking Status", "Duplicate Reason"):
        if column not in classified.columns:
            classified[column] = ""

    if tracking_log is None or classified.empty:
        return classified

    today = date.today()
    this_month = (today.year, today.month)
    last_month_anchor = today.replace(day=1) - timedelta(days=1)
    last_month = (last_month_anchor.year, last_month_anchor.month)

    entries: list[str] = []
    statuses: list[str] = []
    notes: list[str] = []
    duplicate_reasons: list[str] = []

    for _, row in classified.iterrows():
        key = (_clean_id(row.get("Railcar ID")), _clean_number(row.get("Railcar Number")))
        existing_note = str(row.get("Notes") or "").strip()

        missing_row = tracking_log.missing_lookup.get(key)
        if missing_row is not None:
            entries.append(_format_entry(missing_row["Entry #"]))
            statuses.append(STATUS_SOLVED)
            notes.append(existing_note)
            duplicate_reasons.append("")
            continue

        extracted_bol = _normalize_bol_value(row.get("Supplier's BOL"))
        extracted_seals = _normalize_seal_tokens(row.get("Seal Numbers"))

        duplicate_entry = ""
        reason_text = ""
        for candidate in tracking_log.reference_lookup.get(key, []):
            reason = _duplicate_match(
                candidate, extracted_bol, extracted_seals, pdf_text, this_month, last_month
            )
            if reason:
                duplicate_entry = _format_entry(candidate["Entry #"])
                reason_text = reason
                break

        if duplicate_entry:
            note_suffix = f"Duplicado de Entry #{duplicate_entry}: {reason_text}."
            entries.append(duplicate_entry)
            statuses.append(STATUS_DUPLICATE)
            notes.append((existing_note + " " + note_suffix).strip())
            duplicate_reasons.append(
                f"Entry #{duplicate_entry}: {reason_text}"
            )
        else:
            entries.append(counter.next())
            statuses.append(STATUS_NEW)
            notes.append(
                (
                    existing_note
                    + " Nuevo BOL: no está en Missing BOLs ni se detectó duplicado."
                ).strip()
            )
            duplicate_reasons.append("")

    classified["Entry #"] = entries
    classified["Tracking Status"] = statuses
    classified["Notes"] = notes
    classified["Duplicate Reason"] = duplicate_reasons
    return classified


def augment_with_still_missing(
    results: pd.DataFrame, tracking_log: TrackingLog | None
) -> pd.DataFrame:
    """Append synthetic rows for missing-list entries not solved this session."""
    if tracking_log is None or tracking_log.missing.empty:
        return results

    solved_entries: set[str] = set()
    if not results.empty and "Tracking Status" in results.columns:
        solved_mask = results["Tracking Status"].astype(str) == STATUS_SOLVED
        solved_entries = {
            _format_entry(value) for value in results.loc[solved_mask, "Entry #"]
        }

    extra_rows: list[dict[str, object]] = []
    for _, row in tracking_log.missing.iterrows():
        entry = _format_entry(row["Entry #"])
        if entry in solved_entries:
            continue
        extra_rows.append(
            {
                "Entry #": entry,
                "Tracking Status": STATUS_STILL_MISSING,
                "Railcar ID": row["Railcar ID"],
                "Railcar Number": row["Railcar Number"],
                "Railcar Supplier": row["Railcar Supplier"],
                "Commodity": row["Commodity"],
                "Shipper": "",
                "Supplier's BOL": "",
                "Shipped QTY (NET)": "",
                "Quantity Alert": "",
                "Seal Numbers": "",
                "Match Status": "",
                "Duplicate Reason": "",
                "Notes": "Aún no se ha encontrado un BOL para este Entry #.",
                "Source File": "",
                "_BOL Options": "[]",
                "_BOL Choice Required": False,
                "_Quantity Options": "[]",
                "_Quantity Choice Required": False,
                "_Shipper Choice Required": False,
                "_Upload Order": -1,
            }
        )

    if not extra_rows:
        return results

    extra_df = pd.DataFrame(extra_rows)
    columns = (
        list(results.columns)
        if len(results.columns)
        else list(extra_df.columns)
    )
    for col in columns:
        if col not in extra_df.columns:
            extra_df[col] = (
                False
                if col in (
                    "_BOL Choice Required",
                    "_Quantity Choice Required",
                    "_Shipper Choice Required",
                )
                else ""
            )
    extra_df = extra_df[columns]
    return pd.concat([results, extra_df], ignore_index=True)


def order_index(results: pd.DataFrame, order_mode: str) -> list:
    """Return results.index sorted per order_mode: 'status' | 'upload' | 'entry'."""
    if results.empty:
        return list(results.index)

    entry_keys = results["Entry #"].map(parse_entry_number) if "Entry #" in results.columns else 0.0
    if order_mode == "upload":
        upload_keys = pd.to_numeric(
            results.get("_Upload Order", 0), errors="coerce"
        ).fillna(0)
        primary = upload_keys
    elif order_mode == "entry":
        primary = entry_keys
    else:
        group_keys = (
            results["Tracking Status"].map(lambda v: STATUS_GROUP_PRIORITY.get(str(v), 3))
            if "Tracking Status" in results.columns
            else 0
        )
        primary = group_keys

    order_frame = pd.DataFrame(
        {
            "k1": primary,
            "k2": entry_keys,
            "k3": range(len(results)),
        },
        index=results.index,
    )
    return list(order_frame.sort_values(["k1", "k2", "k3"], kind="stable").index)
