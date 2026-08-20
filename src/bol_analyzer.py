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
    "_Upload Order",
]

INTERNAL_COLUMNS = [
    "_BOL Options",
    "_BOL Choice Required",
    "_Quantity Options",
    "_Quantity Choice Required",
    "_Shipper Choice Required",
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
13. Return quantity_candidates with EVERY plausible NET quantity for the shipment.
    Include both LB and GAL values when printed. Never include gross/tare values.
"""

RAILCAR_PATTERN = re.compile(r"\b([A-Z]{4})[\s-]*(\d{1,6})\b", re.IGNORECASE)
PREFERRED_UNIT_PATTERN = re.compile(
    r"\b(LB|LBS|POUNDS?|GAL|GALS|GALLONS?)\b", re.IGNORECASE
)
_QUANTITY_NUMBER_PATTERN = re.compile(r"[-+]?\d[\d.,]*")


def _normalize_seals(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return ",".join(str(v).strip() for v in value if str(v).strip())
    return str(value).strip()


def _railcar_candidates(text: str) -> list[tuple[str, str]]:
    candidates: list[tuple[str, str]] = []
    for match in RAILCAR_PATTERN.finditer(text):
        candidate = (match.group(1).upper(), match.group(2))
        if candidate not in candidates:
            candidates.append(candidate)
    return candidates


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


def _parse_quantity_number(raw: str) -> int | None:
    """Parse a quantity string to a truncated integer (no rounding)."""
    text = str(raw or "").strip()
    if not text:
        return None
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

    if "," in token and "." in token:
        # Rightmost separator is the decimal point.
        if token.rfind(".") > token.rfind(","):
            integer_part = token.rsplit(".", 1)[0].replace(",", "")
        else:
            integer_part = token.rsplit(",", 1)[0].replace(".", "")
    elif "," in token:
        parts = token.split(",")
        if len(parts) > 1 and all(len(p) == 3 for p in parts[1:]) and parts[0].isdigit():
            integer_part = "".join(parts)
        elif len(parts) == 2 and 1 <= len(parts[1]) <= 2:
            integer_part = parts[0]
        else:
            integer_part = "".join(parts)
    elif "." in token:
        parts = token.split(".")
        if len(parts) > 1 and all(len(p) == 3 for p in parts[1:]) and parts[0].isdigit():
            integer_part = "".join(parts)
        elif len(parts) == 2 and 1 <= len(parts[1]) <= 2:
            integer_part = parts[0]
        else:
            # Decimal with 3+ fractional digits, or mixed — truncate at first "."
            integer_part = parts[0]
    else:
        integer_part = token

    digits = re.sub(r"\D", "", integer_part)
    if not digits:
        return None
    return sign * int(digits)


def normalize_quantity_value(raw: object) -> str:
    parsed = _parse_quantity_number(str(raw or ""))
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

    parsed = _parse_quantity_number(quantity)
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
    parsed = _parse_quantity_number(str(value or ""))
    unit_text = str(unit or "").strip().upper()
    unit_match = PREFERRED_UNIT_PATTERN.search(unit_text)
    if parsed is None or unit_match is None:
        return None
    canonical_unit = "LB" if unit_match.group(1).upper().startswith(("LB", "POUND")) else "GAL"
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
            candidate = _candidate(label, candidate_value)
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
    if supplier.casefold() == "olin":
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

    car_id = str(_get("Railcar ID") or "").strip()
    car_num = str(_get("Railcar Number") or "").strip()
    notes = str(_get("Notes") or "")
    if (
        len(car_id) != 4
        or not car_num.isdigit()
        or not (1 <= len(car_num) <= 6)
        or "Invalid or missing railcar" in notes
    ):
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
