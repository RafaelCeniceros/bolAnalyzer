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
from io import BytesIO, StringIO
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
STATUS_INVALID = "Invalid"
STATUS_TAGS = [
    STATUS_STILL_MISSING,
    STATUS_SOLVED,
    STATUS_NEW,
    STATUS_DUPLICATE,
    STATUS_INVALID,
]

# Sort priority used by order_index() for the default "status" order mode:
# Missing-list-derived rows (still missing or solved) first, then New, then
# Duplicate last.
STATUS_GROUP_PRIORITY = {
    STATUS_STILL_MISSING: 0,
    STATUS_SOLVED: 0,
    STATUS_NEW: 1,
    STATUS_DUPLICATE: 2,
    STATUS_INVALID: 3,
}

ORDER_MODES = ["status", "upload", "entry"]

_NOTE_TEXT = {
    "es": {
        "dup_of_entry": "Duplicado de Entry #{entry}: {reason}.",
        "dup_reason": "Entry #{entry}: {reason}",
        "new_bol": "Nuevo BOL: no está en Missing BOLs ni se detectó duplicado.",
        "still_missing": "Aún no se ha encontrado un BOL para este Entry #.",
        "bol_match": "Supplier's PO/BOL coincide",
        "seals_match": "Seals From Inbound BOL coinciden",
        "date_match": "Fecha {date} reciente y mencionada en el PDF",
        "session_bol": "Supplier's PO/BOL coincide con otro BOL de la sesión",
        "session_seals": "Seals coinciden con otro BOL de la sesión",
    },
    "en": {
        "dup_of_entry": "Duplicate of Entry #{entry}: {reason}.",
        "dup_reason": "Entry #{entry}: {reason}",
        "new_bol": "New BOL: not in Missing BOLs and no duplicate detected.",
        "still_missing": "No BOL has been found yet for this Entry #.",
        "bol_match": "Supplier's PO/BOL matches",
        "seals_match": "Seals From Inbound BOL match",
        "date_match": "Date {date} is recent and mentioned in the PDF",
        "session_bol": "Supplier's PO/BOL matches another BOL in this session",
        "session_seals": "Seals match another BOL in this session",
    },
}


def _note_t(language: str, key: str, **values: object) -> str:
    catalog = _NOTE_TEXT.get(language) or _NOTE_TEXT["es"]
    return catalog[key].format(**values)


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
    text = re.sub(r"\s*-\s*", "-", str(value or "").upper())
    tokens: set[str] = set()
    for part in re.split(r"[,\s;/]+", text):
        if not part:
            continue
        range_match = re.fullmatch(r"([A-Z]*)(\d+)-([A-Z]*)(\d+)", part)
        if range_match:
            left_prefix, left_number, right_prefix, right_number = range_match.groups()
            right_prefix = right_prefix or left_prefix
            normalized_range = f"{left_prefix}{left_number}-{right_prefix}{right_number}"
            tokens.update(
                {
                    normalized_range,
                    f"{left_prefix}{left_number}",
                    f"{right_prefix}{right_number}",
                }
            )
            if left_prefix == right_prefix:
                start, end = int(left_number), int(right_number)
                if 0 <= end - start <= 1000:
                    tokens.update(f"{left_prefix}{number}" for number in range(start, end + 1))
            continue
        cleaned = re.sub(r"[^A-Z0-9]", "", part)
        if cleaned:
            tokens.add(cleaned)
    return tokens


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


def parse_clipboard_table(text: str) -> pd.DataFrame:
    """Parse a clipboard paste (TSV preferred, CSV fallback) into a DataFrame."""
    cleaned = str(text or "").strip()
    if not cleaned:
        raise ValueError("El pegado está vacío.")

    frame = pd.read_csv(StringIO(cleaned), sep="\t", dtype=object, engine="python")
    if frame.shape[1] == 1:
        frame = pd.read_csv(StringIO(cleaned), sep=",", dtype=object, engine="python")

    def _row_blank(row: pd.Series) -> bool:
        return all(str(value).strip() in ("", "nan", "None") for value in row)

    if not frame.empty:
        frame = frame.loc[~frame.apply(_row_blank, axis=1)].reset_index(drop=True)

    if frame.empty:
        raise ValueError("El pegado no contiene filas de datos.")
    return frame


def load_tracking_log_from_dataframe(raw: pd.DataFrame) -> TrackingLog:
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


def load_tracking_log(source: str | Path | BinaryIO) -> TrackingLog:
    return load_tracking_log_from_dataframe(_read_sheet(source))


def load_tracking_log_from_paste(ap_text: str, bk_text: str) -> TrackingLog:
    """Build a TrackingLog from two clipboard pastes: columns A–P, then BK status."""
    ap_df = parse_clipboard_table(ap_text)
    bk_df = parse_clipboard_table(bk_text)

    if bk_df.shape[1] != 1:
        raise ValueError(
            f"La columna BK debe ser una sola columna; se recibieron {bk_df.shape[1]}."
        )
    if len(ap_df) != len(bk_df):
        raise ValueError(
            f"A–P y BK deben tener el mismo número de filas de datos "
            f"(A–P={len(ap_df)}, BK={len(bk_df)})."
        )

    # Ensure BK is recognized as Activity Report Status (or last-column fallback).
    bk_header = str(bk_df.columns[0])
    if _normalize_header(bk_header) != _STATUS_HEADER:
        bk_df = bk_df.rename(columns={bk_df.columns[0]: "Activity Report Status"})

    # Avoid duplicate column names if A–P already includes a status-like header.
    status_name = bk_df.columns[0]
    if status_name in ap_df.columns:
        ap_df = ap_df.drop(columns=[status_name])

    merged = pd.concat(
        [ap_df.reset_index(drop=True), bk_df.reset_index(drop=True)],
        axis=1,
    )
    return load_tracking_log_from_dataframe(merged)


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
    language: str = "es",
) -> str:
    candidate_bol = _normalize_bol_value(candidate["Supplier's PO/BOL"])
    if extracted_bol and candidate_bol and (
        extracted_bol == candidate_bol
        or extracted_bol in candidate_bol
        or candidate_bol in extracted_bol
    ):
        return _note_t(language, "bol_match")

    candidate_seals = _normalize_seal_tokens(candidate["Seals From Inbound BOL"])
    if extracted_seals and candidate_seals and (extracted_seals & candidate_seals):
        return _note_t(language, "seals_match")

    log_date = candidate["_log_date"]
    if log_date is not None and (log_date.year, log_date.month) in (this_month, last_month):
        if any(variant in pdf_text for variant in _date_search_variants(log_date)):
            return _note_t(language, "date_match", date=log_date.isoformat())

    return ""


def classify_results(
    results: pd.DataFrame,
    tracking_log: TrackingLog | None,
    pdf_text: str,
    counter: EntryCounter,
    language: str = "es",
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

    for row_index, row in classified.iterrows():
        key = (_clean_id(row.get("Railcar ID")), _clean_number(row.get("Railcar Number")))
        existing_note = str(row.get("Notes") or "").strip()

        missing_row = tracking_log.missing_lookup.get(key)
        if missing_row is not None:
            # The Tracking Log is the first-party source for a Missing BOL's
            # canonical supplier/commodity during guided review.
            classified.at[row_index, "Railcar Supplier"] = str(
                missing_row.get("Railcar Supplier") or ""
            ).strip()
            classified.at[row_index, "Commodity"] = str(
                missing_row.get("Commodity") or ""
            ).strip()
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
                candidate,
                extracted_bol,
                extracted_seals,
                pdf_text,
                this_month,
                last_month,
                language,
            )
            if reason:
                duplicate_entry = _format_entry(candidate["Entry #"])
                reason_text = reason
                break

        if duplicate_entry:
            note_suffix = _note_t(
                language, "dup_of_entry", entry=duplicate_entry, reason=reason_text
            )
            entries.append(duplicate_entry)
            statuses.append(STATUS_DUPLICATE)
            notes.append((existing_note + " " + note_suffix).strip())
            duplicate_reasons.append(
                _note_t(
                    language, "dup_reason", entry=duplicate_entry, reason=reason_text
                )
            )
        else:
            entries.append(counter.next())
            statuses.append(STATUS_NEW)
            notes.append(
                (existing_note + " " + _note_t(language, "new_bol")).strip()
            )
            duplicate_reasons.append("")

    classified["Entry #"] = entries
    classified["Tracking Status"] = statuses
    classified["Notes"] = notes
    classified["Duplicate Reason"] = duplicate_reasons
    return classified


def _match_fingerprint(
    row_id: str, source: str, candidate_id: str, reason: str, evidence: str
) -> str:
    normalized_reason = re.sub(r"\s+", " ", reason.strip()).casefold()
    return "|".join(
        (row_id, source, candidate_id, normalized_reason, evidence.casefold())
    )


def _base_note(value: object) -> str:
    """Remove notes generated by a previous classification pass."""
    text = str(value or "")
    text = re.sub(r"\s*Duplicado de Entry #[^.\n]*\.", " ", text)
    text = re.sub(r"\s*Duplicate of Entry #[^.\n]*\.", " ", text)
    text = re.sub(
        r"\s*Nuevo BOL: no está en Missing BOLs ni se detectó duplicado\.",
        " ",
        text,
    )
    text = re.sub(
        r"\s*New BOL: not in Missing BOLs and no duplicate detected\.",
        " ",
        text,
    )
    return re.sub(r"\s+", " ", text).strip()


def reclassify_session(
    review_items: list[dict[str, object]],
    review_results: dict[str, pd.DataFrame],
    tracking_log: TrackingLog | None,
    duplicate_overrides: set[str] | None = None,
    language: str = "es",
) -> dict[str, pd.DataFrame]:
    """Reclassify every reviewed row in stable file/row order.

    The first valid row for a missing railcar claims it as Solved. Later rows
    can match either Tracking Log history or an earlier Solved/New session row.
    """
    if tracking_log is None:
        return {name: frame.copy() for name, frame in review_results.items()}

    overrides = duplicate_overrides or set()
    output = {name: frame.copy() for name, frame in review_results.items()}
    claimed_missing: set[tuple[str, str]] = set()
    peers: list[dict[str, object]] = []
    next_entry = int(tracking_log.max_entry)
    today = date.today()
    this_month = (today.year, today.month)
    last_month_anchor = today.replace(day=1) - timedelta(days=1)
    last_month = (last_month_anchor.year, last_month_anchor.month)

    for item in review_items:
        source_file = str(item.get("source_file") or "")
        pdf_text = str(item.get("pdf_text") or "")
        frame = output.get(source_file)
        if frame is None:
            continue
        for position, row_index in enumerate(frame.index):
            row = frame.loc[row_index]
            row_id = str(row.get("_Row ID") or f"{source_file}:{position}")
            frame.at[row_index, "_Row ID"] = row_id
            frame.at[row_index, "_Match Fingerprint"] = ""
            base_note = _base_note(row.get("Notes"))

            if bool(row.get("_Invalid BOL")) or str(
                row.get("Tracking Status") or ""
            ) == STATUS_INVALID:
                frame.at[row_index, "Entry #"] = ""
                frame.at[row_index, "Tracking Status"] = STATUS_INVALID
                frame.at[row_index, "Duplicate Reason"] = ""
                frame.at[row_index, "Notes"] = base_note
                continue

            key = (
                _clean_id(row.get("Railcar ID")),
                _clean_number(row.get("Railcar Number")),
            )
            extracted_bol = _normalize_bol_value(row.get("Supplier's BOL"))
            extracted_seals = _normalize_seal_tokens(row.get("Seal Numbers"))
            evidence = ":".join(
                (
                    key[0],
                    key[1],
                    extracted_bol,
                    ",".join(sorted(extracted_seals)),
                )
            )
            missing_row = tracking_log.missing_lookup.get(key)

            if key[0] and key[1] and missing_row is not None and key not in claimed_missing:
                entry = _format_entry(missing_row["Entry #"])
                same_missing = (
                    str(row.get("Tracking Status") or "") == STATUS_SOLVED
                    and _format_entry(row.get("Entry #")) == entry
                )
                frame.at[row_index, "Entry #"] = entry
                frame.at[row_index, "Tracking Status"] = STATUS_SOLVED
                if not same_missing or not str(
                    row.get("Railcar Supplier") or ""
                ).strip():
                    frame.at[row_index, "Railcar Supplier"] = str(
                        missing_row.get("Railcar Supplier") or ""
                    ).strip()
                current_commodity = str(row.get("Commodity") or "").strip()
                if not same_missing or not current_commodity:
                    frame.at[row_index, "Commodity"] = str(
                        missing_row.get("Commodity") or ""
                    ).strip()
                frame.at[row_index, "Duplicate Reason"] = ""
                frame.at[row_index, "Notes"] = base_note
                claimed_missing.add(key)
                peers.append(
                    {
                        "key": key,
                        "entry": entry,
                        "row_id": row_id,
                        "bol": extracted_bol,
                        "seals": extracted_seals,
                    }
                )
                continue

            matched_entry = ""
            matched_reason = ""
            matched_fingerprint = ""
            if key[0] and key[1]:
                for candidate in tracking_log.reference_lookup.get(key, []):
                    reason = _duplicate_match(
                        candidate,
                        extracted_bol,
                        extracted_seals,
                        pdf_text,
                        this_month,
                        last_month,
                        language,
                    )
                    if not reason:
                        continue
                    candidate_entry = _format_entry(candidate["Entry #"])
                    fingerprint = _match_fingerprint(
                        row_id, "tracking", candidate_entry, reason, evidence
                    )
                    if fingerprint in overrides:
                        continue
                    matched_entry, matched_reason = candidate_entry, reason
                    matched_fingerprint = fingerprint
                    break

            if not matched_entry:
                for peer in peers:
                    if peer["key"] != key:
                        continue
                    reason = ""
                    peer_bol = str(peer["bol"])
                    peer_seals = set(peer["seals"])
                    if extracted_bol and peer_bol and (
                        extracted_bol == peer_bol
                        or extracted_bol in peer_bol
                        or peer_bol in extracted_bol
                    ):
                        reason = _note_t(language, "session_bol")
                    elif extracted_seals and peer_seals and extracted_seals & peer_seals:
                        reason = _note_t(language, "session_seals")
                    if not reason:
                        continue
                    fingerprint = _match_fingerprint(
                        row_id, "session", str(peer["row_id"]), reason, evidence
                    )
                    if fingerprint in overrides:
                        continue
                    matched_entry = str(peer["entry"])
                    matched_reason = reason
                    matched_fingerprint = fingerprint
                    break

            if matched_entry:
                frame.at[row_index, "Entry #"] = matched_entry
                frame.at[row_index, "Tracking Status"] = STATUS_DUPLICATE
                frame.at[row_index, "Duplicate Reason"] = _note_t(
                    language, "dup_reason", entry=matched_entry, reason=matched_reason
                )
                frame.at[row_index, "_Match Fingerprint"] = matched_fingerprint
                frame.at[row_index, "Notes"] = (
                    f"{base_note} "
                    + _note_t(
                        language,
                        "dup_of_entry",
                        entry=matched_entry,
                        reason=matched_reason,
                    )
                ).strip()
                continue

            next_entry += 1
            entry = str(next_entry)
            frame.at[row_index, "Entry #"] = entry
            frame.at[row_index, "Tracking Status"] = STATUS_NEW
            frame.at[row_index, "Duplicate Reason"] = ""
            frame.at[row_index, "Notes"] = (
                f"{base_note} {_note_t(language, 'new_bol')}"
            ).strip()
            peers.append(
                {
                    "key": key,
                    "entry": entry,
                    "row_id": row_id,
                    "bol": extracted_bol,
                    "seals": extracted_seals,
                }
            )

    return output


def augment_with_still_missing(
    results: pd.DataFrame,
    tracking_log: TrackingLog | None,
    language: str = "es",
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
                "Notes": _note_t(language, "still_missing"),
                "Source File": "",
                "_BOL Options": "[]",
                "_BOL Choice Required": False,
                "_Quantity Options": "[]",
                "_Quantity Choice Required": False,
                "_Shipper Choice Required": False,
                "_Invalid BOL": False,
                "_Row ID": f"missing:{entry}",
                "_Match Fingerprint": "",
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
                    "_Invalid BOL",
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
