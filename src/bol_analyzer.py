"""BOL extraction prompt, parsing, and catalog validation."""

from __future__ import annotations

import json
import re
from typing import Any

import pandas as pd

from src.catalog import (
    catalog_to_prompt_text,
    commodities_for_supplier,
    shippers_for_supplier_commodity,
)
from src.llm_client import LLMClient

RESULT_COLUMNS = [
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
    "_BOL Options",
    "_BOL Choice Required",
    "_Quantity Options",
    "_Quantity Choice Required",
    "_Shipper Choice Required",
    "_Invalid BOL",
    "_Row ID",
    "_Match Fingerprint",
    "_Upload Order",
]

INTERNAL_COLUMNS = [
    "_BOL Options",
    "_BOL Choice Required",
    "_Quantity Options",
    "_Quantity Choice Required",
    "_Shipper Choice Required",
    "_Invalid BOL",
    "_Row ID",
    "_Match Fingerprint",
    "_Upload Order",
]

# Dependency codes used by the per-file review checklist.
DEP_CATALOG = "catalog_match"
DEP_BOL_CHOICE = "bol_choice"
DEP_QUANTITY = "quantity"
DEP_RAILCAR = "railcar"
DEP_DUPLICATE = "duplicate"
DEP_BOL_MISSING = "bol_missing"
DEP_SHIPPER_CHOICE = "shipper_choice"


def blank_result_row(
    source_file: str = "", upload_order: int = 0, row_id: str = ""
) -> dict[str, Any]:
    """Create a complete pending New BOL row for manual guided entry."""
    row: dict[str, Any] = {column: "" for column in RESULT_COLUMNS}
    row.update(
        {
            "Tracking Status": "New",
            "Match Status": "unmatched",
            "Source File": source_file,
            "_BOL Options": "[]",
            "_BOL Choice Required": False,
            "_Quantity Options": "[]",
            "_Quantity Choice Required": False,
            "_Shipper Choice Required": False,
            "_Invalid BOL": False,
            "_Row ID": row_id,
            "_Match Fingerprint": "",
            "_Upload Order": upload_order,
        }
    )
    return row


SYSTEM_PROMPT = """You are an expert at reading railroad Bill of Lading (BOL) documents.
Extract EVERY distinct BOL / railcar shipment found in the document text.

Rules:
1. A railcar identifier is ALWAYS exactly four letters followed by a railcar number
   of one to six digits. It may be printed together (OLNX718540) or separately
   (OLNX 718540). Preserve leading zeroes in the number. Never use a railroad
   carrier code such as UP/BNSF or a long order/reference number as the railcar.
2. First identify the supplier (Railcar Supplier) by matching against the provided catalog. Prefer exact or closest catalog Supplier names; do not invent suppliers not in the catalog when a close match exists.
3. Then choose Commodity from catalog rows associated with that supplier when possible. Shipper is optional.
4. For shipped_qty_net, return the NET quantity amount only (digits / thousands separators).
   Prefer the LB net value when available; otherwise use GAL. Do not include the unit
   in shipped_qty_net. Never return gross weight. If neither LB nor GAL is found,
   retain any available net amount and explain that neither preferred unit was found.
   Typical NET LB is 10000–250000; typical NET GAL is 20000–29000.
   Printed US amounts look like 178,000.00 or 21450.00 — the .00 (or ,00) is cents,
   never extra thousands digits.
5. Read every value associated with labels such as "Seal No:", including values
   that PDF text extraction places immediately before the label.
6. If no confident catalog match exists, keep the raw PDF value and set match_status to "unmatched".
7. Return ONLY valid JSON with this shape:
{
  "bols": [
    {
      "railcar_id": "GATX",
      "railcar_number": "32672",
      "railcar_supplier": "PILOT",
      "commodity": "PILOT B99",
      "suppliers_bol": "24010700",
      "bol_candidates": [
        {"label": "BILL OF LADING NUMBER", "value": "PILOT-2BIO-SG-063026"}
      ],
      "shipped_qty_net": "180610",
      "quantity_candidates": [
        {"value": "180610", "unit": "LB", "label": "NET WEIGHT"},
        {"value": "21450", "unit": "GAL", "label": "NET VOLUME"}
      ],
      "seal_numbers": "7439857,7439860",
      "shipper": "optional if found",
      "match_status": "matched" | "unmatched" | "partial",
      "notes": "short note if needed"
    }
  ]
}
8. If multiple BOLs appear in one PDF, return one object per BOL.
9. seal_numbers may be a string (comma-separated) or an array of strings.
10. Do not omit fields; use empty string when unknown.
11. For suppliers_bol, preserve the COMPLETE value, including every letter,
    number, slash and hyphen. Rejoin values split by PDF line wrapping. For
    example, "PILOT-2BIO-S" followed by "G-063026" is
    "PILOT-2BIO-SG-063026", not a truncated value.
12. Return bol_candidates with every plausible labeled PO/BOL option in that
    shipment. Keep the exact label (for example "OLIN REFERENCE NO",
    "OLIN ORDER NUMBER", or "BILL OF LADING NUMBER") and exact complete value.
    When one BOL number covers multiple railcars, repeat that complete candidate
    for every affected railcar. When each railcar has its own number, associate
    only the correct candidate with each railcar.
    When a document labels two references as "Shipment / order", return them as
    TWO candidates (SHIPMENT NUMBER and ORDER NUMBER), never joined with "/".
13. Return quantity_candidates with EVERY plausible NET quantity for the shipment.
    Include both LB and GAL values when printed. Never include gross/tare values.
"""

RAILCAR_PATTERN = re.compile(r"\b([A-Z]{4})[\s-]*(\d{1,6})\b", re.IGNORECASE)
PREFERRED_UNIT_PATTERN = re.compile(
    r"\b(LB|LBS|POUNDS?|GAL|GALS|GALLONS?)\b", re.IGNORECASE
)
_QUANTITY_NUMBER_PATTERN = re.compile(r"[-+]?\d[\d.,]*")
# Typical railcar NET amounts. Used only to disambiguate separators, not to reject values.
_LB_QTY_RANGE = (10_000, 250_000)
_GAL_QTY_RANGE = (20_000, 29_000)


def normalize_seal_numbers(value: Any) -> str:
    """Canonicalize seals as comma-space tokens while preserving hyphen ranges."""
    if value is None:
        return ""
    if isinstance(value, list):
        value = ",".join(str(v).strip() for v in value if str(v).strip())
    text = re.sub(r"\s*-\s*", "-", str(value).strip())
    parts = re.split(r"[,;\n\r\s]+", text)
    normalized: list[str] = []
    for part in parts:
        token = part.strip().strip(",;")
        if token and token not in normalized:
            normalized.append(token)
    return ", ".join(normalized)


def _normalize_seals(value: Any) -> str:
    return normalize_seal_numbers(value)


def _railcar_candidates(text: str) -> list[tuple[str, str]]:
    candidates: list[tuple[str, str]] = []
    for match in RAILCAR_PATTERN.finditer(text):
        candidate = (match.group(1).upper(), match.group(2))
        if candidate not in candidates:
            candidates.append(candidate)
    return candidates


def normalize_railcar_fields(car_id: object, car_number: object) -> tuple[str, str]:
    """Normalize typed railcar values; accept GATX718540 pasted in either field."""
    raw_id = str(car_id or "").strip().upper()
    raw_num = str(car_number or "").strip()
    compact = re.sub(r"[\s-]+", "", f"{raw_id}{raw_num}")
    match = RAILCAR_PATTERN.search(compact) or RAILCAR_PATTERN.search(
        f"{raw_id} {raw_num}"
    )
    if match:
        return match.group(1).upper(), match.group(2)
    clean_id = re.sub(r"[^A-Za-z]", "", raw_id).upper()
    clean_num = re.sub(r"\D", "", raw_num)
    return clean_id, clean_num


def railcar_fields_valid(car_id: object, car_number: object) -> bool:
    car_id_text = str(car_id or "").strip()
    car_number_text = str(car_number or "").strip()
    return (
        len(car_id_text) == 4
        and car_id_text.isalpha()
        and car_number_text.isdigit()
        and 1 <= len(car_number_text) <= 6
    )


def clear_invalid_railcar_note(notes: object) -> str:
    return re.sub(
        r"\s*Invalid or missing railcar ID/number\.\s*",
        " ",
        str(notes or ""),
    ).strip()


def _normalize_railcar(item: dict[str, Any], pdf_text: str) -> None:
    car_id = re.sub(r"[^A-Za-z]", "", str(item.get("railcar_id") or "")).upper()
    number = re.sub(r"\D", "", str(item.get("railcar_number") or ""))
    current_valid = len(car_id) == 4 and 1 <= len(number) <= 6

    bol_value = str(item.get("suppliers_bol") or "")
    bol_match = RAILCAR_PATTERN.search(bol_value)
    candidates = _railcar_candidates(pdf_text)
    if bol_match:
        car_id, number = bol_match.group(1).upper(), bol_match.group(2)
    elif not current_valid and len(candidates) == 1:
        car_id, number = candidates[0]

    item["railcar_id"] = car_id if len(car_id) == 4 else ""
    item["railcar_number"] = number if 1 <= len(number) <= 6 else ""
    if not item["railcar_id"] or not item["railcar_number"]:
        item["notes"] = (
            str(item.get("notes") or "") + " Invalid or missing railcar ID/number."
        ).strip()


def _canonical_qty_unit(text: str) -> str | None:
    match = PREFERRED_UNIT_PATTERN.search(str(text or ""))
    if not match:
        return None
    token = match.group(1).upper()
    return "LB" if token.startswith(("LB", "POUND")) else "GAL"


def _qty_in_range(value: int, unit: str | None) -> bool:
    amount = abs(value)
    if unit == "GAL":
        low, high = _GAL_QTY_RANGE
        return low <= amount <= high
    if unit == "LB":
        low, high = _LB_QTY_RANGE
        return low <= amount <= high
    lb_low, lb_high = _LB_QTY_RANGE
    gal_low, gal_high = _GAL_QTY_RANGE
    return lb_low <= amount <= lb_high or gal_low <= amount <= gal_high


def _int_from_digits(text: str) -> int | None:
    digits = re.sub(r"\D", "", text)
    if not digits:
        return None
    return int(digits)


def _parse_thousands_integer(token: str) -> int | None:
    """Parse a number that has no decimal part (optional thousands separators)."""
    token = str(token or "").strip()
    if not token or not re.search(r"\d", token):
        return None
    if "," in token and "." in token:
        return _int_from_digits(token)
    sep = "," if "," in token else "." if "." in token else None
    if sep is None:
        return _int_from_digits(token)
    parts = token.split(sep)
    if not parts or not all(part.isdigit() for part in parts):
        return _int_from_digits(token)
    if all(len(part) == 3 for part in parts[1:]):
        return int("".join(parts))
    return None


def _add_qty_candidate(
    candidates: list[tuple[int, str]], value: int | None, kind: str
) -> None:
    if value is None:
        return
    item = (value, kind)
    if item not in candidates:
        candidates.append(item)


def _add_integer_left(
    candidates: list[tuple[int, str]], left: str, clean_kind: str
) -> None:
    """Parse the integer side after stripping a decimal/cents suffix.

    Do not concatenate a leftover 1-2 digit group (that is the .00 → ,00 bug).
    Repair OCR like 178,00 into 178000 when it looks like a broken thousands group.
    """
    thousands = _parse_thousands_integer(left)
    if thousands is not None:
        _add_qty_candidate(candidates, thousands, clean_kind)
        return
    parts = [part for part in re.split(r"[.,]", left) if part != ""]
    if (
        len(parts) == 2
        and all(part.isdigit() for part in parts)
        and 1 <= len(parts[0]) <= 3
        and parts[0][0] != "0"
        and 1 <= len(parts[1]) <= 2
    ):
        _add_qty_candidate(
            candidates, int(parts[0] + parts[1].ljust(3, "0")), "padded"
        )
        return
    if len(parts) == 1 and parts[0].isdigit():
        _add_qty_candidate(candidates, int(parts[0]), clean_kind)


def _quantity_interpretations(token: str) -> list[tuple[int, str]]:
    """Return (integer, kind) readings of a numeric token.

    kind ranks how the value was produced so .00/,00 cents beat concatenating
    those digits as extra thousands.
    """
    candidates: list[tuple[int, str]] = []
    if not token:
        return candidates

    # Trailing 1-2 digits are cents: 178000.00, 178,000.00, 178,000,00, 21.450,00
    cents = re.match(r"^(.+)[.,](\d{1,2})$", token)
    if cents:
        left = cents.group(1)
        _add_integer_left(candidates, left, "cents")
        last = cents.group(2)
        if left.isdigit() and 1 <= len(left) <= 3 and left[0] != "0":
            _add_qty_candidate(candidates, int(left + last.ljust(3, "0")), "padded")

    # Trailing 3-digit group: thousands (178.000) or 3 decimal places (24645.000)
    grouped = re.match(r"^(.+)[.,](\d{3})$", token)
    if grouped:
        left = grouped.group(1)
        _add_integer_left(candidates, left, "decimal3")
        if left.isdigit() and left[0] != "0":
            _add_qty_candidate(
                candidates, int(left + grouped.group(2)), "thousands"
            )

    thousands = _parse_thousands_integer(token)
    if thousands is not None:
        _add_qty_candidate(candidates, thousands, "thousands")

    # Last resort: every digit, including a concatenated .00 → used only if
    # nothing plausible lands in the typical LB/GAL range.
    _add_qty_candidate(candidates, _int_from_digits(token), "joined")
    return candidates


_KIND_RANK = {
    "cents": 0,
    "thousands": 1,
    "padded": 2,
    "decimal3": 3,
    "joined": 9,
}


def _parse_quantity_number(raw: str, unit: str | None = None) -> int | None:
    """Parse a quantity string to a truncated integer (no rounding)."""
    text = str(raw or "").strip()
    if not text:
        return None
    if unit is None:
        unit = _canonical_qty_unit(text)
    # Drop unit tokens before parsing.
    text = PREFERRED_UNIT_PATTERN.sub(" ", text)
    text = text.strip()
    match = _QUANTITY_NUMBER_PATTERN.search(text.replace(" ", ""))
    if not match:
        return None
    token = match.group(0).rstrip(".,")
    if not re.search(r"\d", token):
        return None
    sign = -1 if token.startswith("-") else 1
    token = token.lstrip("+-")

    candidates = _quantity_interpretations(token)
    if not candidates:
        return None

    def _score(item: tuple[int, str]) -> tuple[int, int, int]:
        value, kind = item
        in_range = 0 if _qty_in_range(value, unit) else 1
        typical = 0 if _qty_in_range(value, None) else 1
        return (in_range, _KIND_RANK.get(kind, 5), typical)

    value, _kind = min(candidates, key=_score)
    return sign * value


def normalize_quantity_value(raw: object, unit: str | None = None) -> str:
    parsed = _parse_quantity_number(str(raw or ""), unit=unit)
    return f"{parsed:,}" if parsed is not None else ""


def _normalize_quantity(item: dict[str, Any], pdf_text: str) -> None:
    quantity = str(item.get("shipped_qty_net") or "").strip()
    unit_match = PREFERRED_UNIT_PATTERN.search(quantity)
    if not unit_match and quantity:
        numeric = re.sub(r"[^\d.,]", "", quantity)
        if numeric:
            source_match = re.search(
                re.escape(numeric)
                + r"\s*(LB|LBS|POUNDS?|GAL|GALS|GALLONS?)\b",
                pdf_text,
                re.IGNORECASE,
            )
            if source_match:
                unit_match = source_match

    unit = _canonical_qty_unit(unit_match.group(0)) if unit_match else None
    parsed = _parse_quantity_number(quantity, unit=unit)
    if parsed is not None:
        item["shipped_qty_net"] = f"{parsed:,}"
    else:
        cleaned = PREFERRED_UNIT_PATTERN.sub("", quantity).strip(" ,")
        item["shipped_qty_net"] = cleaned

    if unit_match:
        item["quantity_alert"] = ""
    else:
        item["quantity_alert"] = "ALERTA: no se encontró cantidad NET en LB ni GAL."
        item["notes"] = (
            str(item.get("notes") or "") + " No NET quantity in LB or GAL found."
        ).strip()


def _quantity_candidate(value: object, unit: object, label: object = "") -> dict[str, str] | None:
    unit_text = str(unit or "").strip()
    canonical_unit = _canonical_qty_unit(unit_text) or _canonical_qty_unit(str(value or ""))
    parsed = _parse_quantity_number(str(value or ""), unit=canonical_unit)
    if parsed is None or canonical_unit is None:
        return None
    return {
        "value": f"{parsed:,}",
        "unit": canonical_unit,
        "label": str(label or "").strip(),
    }


def _quantity_options(item: dict[str, Any], pdf_text: str) -> tuple[list[dict[str, str]], bool]:
    """Normalize LLM and text-derived NET quantity candidates."""
    options: list[dict[str, str]] = []
    raw_options = item.get("quantity_candidates")
    if isinstance(raw_options, list):
        for raw in raw_options:
            if not isinstance(raw, dict):
                continue
            option = _quantity_candidate(
                raw.get("value") or raw.get("amount"),
                raw.get("unit"),
                raw.get("label") or raw.get("context"),
            )
            if option and option not in options:
                options.append(option)

    # Keep the selected LLM value as an option whenever its unit is known.
    current_raw = str(item.get("shipped_qty_net") or "")
    current_unit = PREFERRED_UNIT_PATTERN.search(current_raw)
    if current_unit:
        option = _quantity_candidate(current_raw, current_unit.group(1), "Detected NET")
        if option and option not in options:
            options.append(option)

    # Recover explicit NET amount/unit pairs that the model may have omitted.
    for match in re.finditer(
        r"\bNET(?:\s+(?:WEIGHT|WT|VOLUME|QTY))?[^0-9]{0,30}"
        r"(\d[\d,.\s]*)\s*(LB|LBS|POUNDS?|GAL|GALS|GALLONS?)\b",
        pdf_text,
        re.IGNORECASE,
    ):
        option = _quantity_candidate(match.group(1), match.group(2), "NET")
        if option and option not in options:
            options.append(option)

    # Prefer LB, then GAL, preserving order within each unit.
    options.sort(key=lambda option: 0 if option["unit"] == "LB" else 1)
    if options:
        current = str(item.get("shipped_qty_net") or "").strip()
        if not current:
            item["shipped_qty_net"] = options[0]["value"]
        item["quantity_alert"] = ""
    return options, len(options) > 1


def _extract_seals_near_label(pdf_text: str) -> str:
    label = re.search(r"\bSeal\s*(?:No\.?|Numbers?)\s*:", pdf_text, re.IGNORECASE)
    if not label:
        return ""
    window = pdf_text[max(0, label.start() - 140) : label.end() + 140]
    candidates = re.findall(r"\b\d{4,}(?:\s*,\s*\d{4,})+\b", window)
    if not candidates:
        candidates = re.findall(r"\b\d{5,10}\b", window)
    if not candidates:
        return ""
    # Seal groups are typically multiple medium-length numbers; favor those.
    candidates.sort(
        key=lambda value: (value.count(","), -abs(len(value.replace(" ", "")) - 11)),
        reverse=True,
    )
    return re.sub(r"\s*,\s*", ",", candidates[0])


def _candidate(label: str, value: str) -> dict[str, str]:
    return {
        "label": re.sub(r"\s+", " ", label).strip().upper().rstrip(":"),
        "value": re.sub(r"\s+", "", value).strip(),
    }


def _expand_bol_candidate(label: str, value: str) -> list[dict[str, str]]:
    """Split explicitly labeled Shipment / Order pairs without splitting real IDs."""
    normalized_label = re.sub(r"\s+", " ", str(label)).strip()
    normalized_value = re.sub(r"\s+", "", str(value)).strip()
    label_key = normalized_label.casefold()
    if "shipment" in label_key and "order" in label_key:
        parts = [part for part in normalized_value.split("/") if part]
        if len(parts) == 2:
            return [
                _candidate("SHIPMENT NUMBER", parts[0]),
                _candidate("ORDER NUMBER", parts[1]),
            ]
    return [_candidate(normalized_label, normalized_value)]


def _document_bol_candidates(pdf_text: str) -> list[dict[str, str]]:
    """Recover high-confidence candidates damaged by PDF line wrapping."""
    candidates: list[dict[str, str]] = []

    wrapped = re.search(
        r"BILL\s+OF\s+LADING\s*\n\s*NUMBER\s*\n"
        r"\s*([A-Z0-9][A-Z0-9/-]*)\s*\n\s*([A-Z0-9][A-Z0-9/-]*)",
        pdf_text,
        re.IGNORECASE,
    )
    if wrapped and ("-" in wrapped.group(1) or "-" in wrapped.group(2)):
        candidates.append(
            _candidate("BILL OF LADING NUMBER", wrapped.group(1) + wrapped.group(2))
        )

    inline = re.finditer(
        r"(BILL\s+OF\s+LADING\s+NUMBER|SUPPLIER(?:'S)?\s+(?:PO|BOL))[ \t]*:?[ \t]*"
        r"([A-Z0-9][A-Z0-9/-]{3,})",
        pdf_text,
        re.IGNORECASE,
    )
    for match in inline:
        candidates.append(_candidate(match.group(1), match.group(2)))

    shipment_order = re.search(
        r"(?:OUR\s+REFERENCES?\s*)?\(\s*SHIPMENT\s*/\s*ORDER\s*\)"
        r"\s*[/:\-]?\s*(\d{6,14})\s*/\s*(\d{6,14})",
        pdf_text,
        re.IGNORECASE,
    )
    if shipment_order:
        candidates.extend(
            [
                _candidate("SHIPMENT NUMBER", shipment_order.group(1)),
                _candidate("ORDER NUMBER", shipment_order.group(2)),
            ]
        )

    # OLIN's PDF text is column-ordered: values can appear far from labels.
    if "OLIN ORDER NUMBER" in pdf_text.upper() and "OLIN REFERENCE NO" in pdf_text.upper():
        order_match = re.search(r"Date\s+Printed:\s*\n\s*(\d{8,12})", pdf_text, re.IGNORECASE)
        order_region = re.search(
            r"OLIN ORDER NUMBER(?P<body>.*?)(?:Seal\s+No:|PAGE\s+1)",
            pdf_text,
            re.IGNORECASE | re.DOTALL,
        )
        if order_match:
            candidates.append(_candidate("OLIN ORDER NUMBER", order_match.group(1)))
        if order_region:
            long_numbers = re.findall(r"(?m)^\s*(\d{8,12})\s*$", order_region.group("body"))
            reference_values = [
                value
                for value in long_numbers
                if not order_match or value != order_match.group(1)
            ]
            if reference_values:
                candidates.append(_candidate("OLIN REFERENCE NO", reference_values[0]))

    unique: list[dict[str, str]] = []
    for candidate in candidates:
        if candidate["value"] and candidate not in unique:
            unique.append(candidate)
    return unique


def _normalize_llm_candidates(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    candidates: list[dict[str, str]] = []
    for option in value:
        if not isinstance(option, dict):
            continue
        label = str(option.get("label") or "").strip()
        candidate_value = str(option.get("value") or "").strip()
        if label and candidate_value:
            for candidate in _expand_bol_candidate(label, candidate_value):
                if candidate not in candidates:
                    candidates.append(candidate)
    return candidates


def _resolve_supplier_bol(
    item: dict[str, Any],
    document_candidates: list[dict[str, str]],
    bol_preferences: dict[str, str],
) -> tuple[list[dict[str, str]], bool]:
    options = _normalize_llm_candidates(item.get("bol_candidates"))
    current = re.sub(r"\s+", "", str(item.get("suppliers_bol") or "")).strip()

    # A single document-level candidate is safe to share across all railcars.
    if len(document_candidates) == 1 and document_candidates[0] not in options:
        options.append(document_candidates[0])
    # OLIN documents expose two explicit alternatives that require user choice.
    supplier = str(item.get("railcar_supplier") or "").strip()
    document_labels = {candidate["label"] for candidate in document_candidates}
    has_shipment_order_pair = {
        "SHIPMENT NUMBER",
        "ORDER NUMBER",
    }.issubset(document_labels)
    if has_shipment_order_pair and "/" in current:
        current = ""
    if supplier.casefold() == "olin" or has_shipment_order_pair:
        for candidate in document_candidates:
            if candidate not in options:
                options.append(candidate)

    for option in options:
        if current and (
            option["value"].casefold() == current.casefold()
            or option["value"].casefold().startswith(current.casefold())
        ):
            current = option["value"]
            break

    preference = bol_preferences.get(supplier.casefold(), "")
    preferred = next(
        (option for option in options if option["label"].casefold() == preference.casefold()),
        None,
    )
    if preferred:
        current = preferred["value"]
        choice_required = False
    elif len(options) == 1:
        current = options[0]["value"]
        choice_required = False
    elif len(options) > 1:
        choice_required = True
    else:
        choice_required = False

    item["suppliers_bol"] = current
    return options, choice_required


def _validate_row(row: dict[str, Any], catalog: pd.DataFrame) -> dict[str, Any]:
    supplier = str(row.get("railcar_supplier") or "").strip()
    commodity = str(row.get("commodity") or "").strip()
    shipper = str(row.get("shipper") or "").strip()
    status = str(row.get("match_status") or "").strip().lower() or "unmatched"
    notes = str(row.get("notes") or "").strip()
    shipper_choice_required = False

    if not supplier:
        status = "unmatched"
        notes = (notes + " Missing supplier.").strip()
        row["match_status"] = status
        row["notes"] = notes
        row["shipper_choice_required"] = False
        return row

    suppliers = {s.casefold(): s for s in catalog["Supplier"].unique() if s}
    if supplier.casefold() in suppliers:
        supplier_canon = suppliers[supplier.casefold()]
        row["railcar_supplier"] = supplier_canon
        commodities = {
            c.casefold(): c for c in commodities_for_supplier(catalog, supplier_canon)
        }

        if commodity and commodity.casefold() in commodities:
            commodity_canon = commodities[commodity.casefold()]
            row["commodity"] = commodity_canon
            pair_shippers = shippers_for_supplier_commodity(
                catalog, supplier_canon, commodity_canon
            )
            pair_map = {s.casefold(): s for s in pair_shippers}
            if shipper and shipper.casefold() in pair_map:
                row["shipper"] = pair_map[shipper.casefold()]
            elif len(pair_shippers) == 1:
                row["shipper"] = pair_shippers[0]
            elif len(pair_shippers) > 1:
                # Multiple catalog shippers for this pair — user must choose.
                if shipper and shipper.casefold() not in pair_map:
                    row["shipper"] = ""
                shipper_choice_required = not str(row.get("shipper") or "").strip()
            else:
                # No shippers in catalog for this pair — shipper stays optional.
                pass
            status = "matched"
        elif not commodity:
            status = "partial"
            notes = (notes + " Partial catalog match: missing commodity.").strip()
        else:
            status = "unmatched"
            notes = (
                notes + " Supplier found but commodity not in catalog."
            ).strip()
    else:
        status = "unmatched"
        notes = (notes + " Supplier not in catalog.").strip()

    row["match_status"] = status
    row["notes"] = notes
    row["shipper_choice_required"] = shipper_choice_required
    return row


def analyze_pdf_text(
    client: LLMClient,
    pdf_text: str,
    catalog: pd.DataFrame,
    source_file: str = "",
    bol_preferences: dict[str, str] | None = None,
) -> pd.DataFrame:
    bol_preferences = bol_preferences or {}
    document_candidates = _document_bol_candidates(pdf_text)
    catalog_text = catalog_to_prompt_text(catalog)
    user_prompt = f"""Canonical catalog (Supplier | Commodity | Shipper):
{catalog_text}

---
PDF text to analyze:
{pdf_text}
"""
    data = client.complete_json(SYSTEM_PROMPT, user_prompt)
    if isinstance(data, list):
        bols = data
    elif isinstance(data, dict):
        bols = data.get("bols") or data.get("results") or data.get("items") or []
        if not bols and any(k in data for k in ("railcar_id", "railcar_number")):
            bols = [data]
    else:
        bols = []

    rows: list[dict[str, str]] = []
    for item in bols:
        if not isinstance(item, dict):
            continue
        _normalize_railcar(item, pdf_text)
        _normalize_quantity(item, pdf_text)
        quantity_options, quantity_choice_required = _quantity_options(item, pdf_text)
        if not _normalize_seals(item.get("seal_numbers")):
            item["seal_numbers"] = _extract_seals_near_label(pdf_text)
        item = _validate_row(item, catalog)
        bol_options, bol_choice_required = _resolve_supplier_bol(
            item, document_candidates, bol_preferences
        )
        seals = _normalize_seals(item.get("seal_numbers"))
        rows.append(
            {
                "Tracking Status": "",
                "Entry #": "",
                "Railcar ID": str(item.get("railcar_id") or "").strip(),
                "Railcar Number": str(item.get("railcar_number") or "").strip(),
                "Railcar Supplier": str(item.get("railcar_supplier") or "").strip(),
                "Commodity": str(item.get("commodity") or "").strip(),
                "Shipper": str(item.get("shipper") or "").strip(),
                "Supplier's BOL": str(item.get("suppliers_bol") or "").strip(),
                "Shipped QTY (NET)": str(item.get("shipped_qty_net") or "").strip(),
                "Quantity Alert": str(item.get("quantity_alert") or "").strip(),
                "Seal Numbers": seals,
                "Match Status": str(item.get("match_status") or "").strip(),
                "Duplicate Reason": "",
                "Notes": str(item.get("notes") or "").strip(),
                "Source File": source_file,
                "_BOL Options": json.dumps(bol_options, ensure_ascii=False),
                "_BOL Choice Required": bol_choice_required,
                "_Quantity Options": json.dumps(quantity_options, ensure_ascii=False),
                "_Quantity Choice Required": quantity_choice_required,
                "_Shipper Choice Required": bool(item.get("shipper_choice_required")),
                "_Invalid BOL": False,
                "_Row ID": "",
                "_Match Fingerprint": "",
                "_Upload Order": 0,
            }
        )

    if not rows:
        return pd.DataFrame(columns=RESULT_COLUMNS)
    return pd.DataFrame(rows, columns=RESULT_COLUMNS)


def dataframe_to_tsv(df: pd.DataFrame) -> str:
    """Tab-separated values suitable for pasting into Excel."""
    # Prefer user-facing columns without Notes for clipboard paste; keep Match Status.
    preferred = [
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
        "Source File",
    ]
    cols = [c for c in preferred if c in df.columns]
    return df[cols].to_csv(index=False, sep="\t")


def dataframe_to_excel_bytes(df: pd.DataFrame) -> bytes:
    from io import BytesIO

    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        df.drop(columns=INTERNAL_COLUMNS, errors="ignore").to_excel(
            writer, index=False, sheet_name="BOL Results"
        )
    return buffer.getvalue()


def file_dependencies(row: pd.Series | dict[str, Any]) -> list[str]:
    """Return open dependency codes that block validating a reviewed BOL row."""

    def _get(key: str) -> Any:
        if isinstance(row, dict):
            return row.get(key)
        return row.get(key) if key in row.index else None

    if str(_get("Tracking Status") or "").strip() == "Invalid":
        return []

    deps: list[str] = []
    match_status = str(_get("Match Status") or "").strip().casefold()
    if match_status in ("unmatched", "partial"):
        deps.append(DEP_CATALOG)

    if bool(_get("_BOL Choice Required")):
        deps.append(DEP_BOL_CHOICE)

    if bool(_get("_Shipper Choice Required")):
        deps.append(DEP_SHIPPER_CHOICE)

    if bool(_get("_Quantity Choice Required")) or str(
        _get("Quantity Alert") or ""
    ).strip():
        deps.append(DEP_QUANTITY)

    if not railcar_fields_valid(_get("Railcar ID"), _get("Railcar Number")):
        deps.append(DEP_RAILCAR)

    tracking = str(_get("Tracking Status") or "").strip()
    if tracking == "Duplicate":
        deps.append(DEP_DUPLICATE)

    bol = str(_get("Supplier's BOL") or "").strip()
    if not bol and tracking != "Duplicate":
        deps.append(DEP_BOL_MISSING)

    return deps


def row_dependencies_resolved(row: pd.Series | dict[str, Any]) -> bool:
    """True when only duplicate confirmation (or nothing) remains.

    Duplicate is informational: the reviewer must explicitly confirm it in the
    UI, but it is still listed by ``file_dependencies``. Callers that need the
    open *actionable* deps should filter out ``DEP_DUPLICATE``.
    """
    actionable = [d for d in file_dependencies(row) if d != DEP_DUPLICATE]
    return not actionable
