"""BOL extraction prompt, parsing, and catalog validation."""

from __future__ import annotations

import json
import re
from typing import Any

import pandas as pd

from src.catalog import (
    catalog_to_prompt_text,
    commodities_for_supplier,
    shippers_for_supplier,
)
from src.llm_client import LLMClient

RESULT_COLUMNS = [
    "Entry #",
    "Railcar ID",
    "Railcar Number",
    "Railcar Supplier",
    "Commodity",
    "Supplier's BOL",
    "Shipped QTY (NET)",
    "Quantity Alert",
    "Seal Numbers",
    "Match Status",
    "Notes",
    "Source File",
    "_BOL Options",
    "_BOL Choice Required",
]

INTERNAL_COLUMNS = ["_BOL Options", "_BOL Choice Required"]

SYSTEM_PROMPT = """You are an expert at reading railroad Bill of Lading (BOL) documents.
Extract EVERY distinct BOL / railcar shipment found in the document text.

Rules:
1. A railcar identifier is ALWAYS exactly four letters followed by a railcar number
   of one to six digits. It may be printed together (OLNX718540) or separately
   (OLNX 718540). Preserve leading zeroes in the number. Never use a railroad
   carrier code such as UP/BNSF or a long order/reference number as the railcar.
2. First identify the supplier (Railcar Supplier) by matching against the provided catalog. Prefer exact or closest catalog Supplier names; do not invent suppliers not in the catalog when a close match exists.
3. Then choose Commodity and Shipper only from catalog rows associated with that supplier when possible.
4. For shipped_qty_net, return the NET quantity including its unit. Prefer LB
   whenever a net LB value is printed. If no LB value exists, use the net GAL
   value. Never return gross weight. If neither LB nor GAL is found, retain any
   available net quantity and explain that neither preferred unit was found.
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
      "shipped_qty_net": "180,610",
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
"""

RAILCAR_PATTERN = re.compile(r"\b([A-Z]{4})[\s-]*(\d{1,6})\b", re.IGNORECASE)
PREFERRED_UNIT_PATTERN = re.compile(
    r"\b(LB|LBS|POUNDS?|GAL|GALS|GALLONS?)\b", re.IGNORECASE
)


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


def _normalize_quantity(item: dict[str, Any], pdf_text: str) -> None:
    quantity = str(item.get("shipped_qty_net") or "").strip()
    unit_match = PREFERRED_UNIT_PATTERN.search(quantity)
    if not unit_match and quantity:
        escaped = re.escape(quantity).replace(r"\ ", r"\s*")
        source_match = re.search(
            escaped + r"\s*(LB|LBS|POUNDS?|GAL|GALS|GALLONS?)\b",
            pdf_text,
            re.IGNORECASE,
        )
        if source_match:
            quantity = f"{quantity} {source_match.group(1).upper()}"
            unit_match = PREFERRED_UNIT_PATTERN.search(quantity)

    item["shipped_qty_net"] = quantity
    if unit_match:
        item["quantity_alert"] = ""
    else:
        item["quantity_alert"] = "ALERTA: no se encontró cantidad NET en LB ni GAL."
        item["notes"] = (
            str(item.get("notes") or "") + " No NET quantity in LB or GAL found."
        ).strip()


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

    if not supplier:
        status = "unmatched"
        notes = (notes + " Missing supplier.").strip()
        row["match_status"] = status
        row["notes"] = notes
        return row

    suppliers = {s.casefold(): s for s in catalog["Supplier"].unique() if s}
    if supplier.casefold() in suppliers:
        supplier_canon = suppliers[supplier.casefold()]
        row["railcar_supplier"] = supplier_canon
        commodities = {c.casefold(): c for c in commodities_for_supplier(catalog, supplier_canon)}
        shippers = {s.casefold(): s for s in shippers_for_supplier(catalog, supplier_canon)}

        commodity_ok = not commodity or commodity.casefold() in commodities
        shipper_ok = not shipper or shipper.casefold() in shippers

        if commodity and commodity.casefold() in commodities:
            row["commodity"] = commodities[commodity.casefold()]
        if shipper and shipper.casefold() in shippers:
            row["shipper"] = shippers[shipper.casefold()]

        if commodity_ok and shipper_ok:
            status = "matched"
        elif commodity_ok or shipper_ok:
            status = "partial"
            notes = (notes + " Partial catalog match.").strip()
        else:
            status = "unmatched"
            notes = (notes + " Supplier found but commodity/shipper not in catalog.").strip()
    else:
        status = "unmatched"
        notes = (notes + " Supplier not in catalog.").strip()

    row["match_status"] = status
    row["notes"] = notes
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
        if not _normalize_seals(item.get("seal_numbers")):
            item["seal_numbers"] = _extract_seals_near_label(pdf_text)
        item = _validate_row(item, catalog)
        bol_options, bol_choice_required = _resolve_supplier_bol(
            item, document_candidates, bol_preferences
        )
        seals = _normalize_seals(item.get("seal_numbers"))
        rows.append(
            {
                "Entry #": "",
                "Railcar ID": str(item.get("railcar_id") or "").strip(),
                "Railcar Number": str(item.get("railcar_number") or "").strip(),
                "Railcar Supplier": str(item.get("railcar_supplier") or "").strip(),
                "Commodity": str(item.get("commodity") or "").strip(),
                "Supplier's BOL": str(item.get("suppliers_bol") or "").strip(),
                "Shipped QTY (NET)": str(item.get("shipped_qty_net") or "").strip(),
                "Quantity Alert": str(item.get("quantity_alert") or "").strip(),
                "Seal Numbers": seals,
                "Match Status": str(item.get("match_status") or "").strip(),
                "Notes": str(item.get("notes") or "").strip(),
                "Source File": source_file,
                "_BOL Options": json.dumps(bol_options, ensure_ascii=False),
                "_BOL Choice Required": bol_choice_required,
            }
        )

    if not rows:
        return pd.DataFrame(columns=RESULT_COLUMNS)
    return pd.DataFrame(rows, columns=RESULT_COLUMNS)


def dataframe_to_tsv(df: pd.DataFrame) -> str:
    """Tab-separated values suitable for pasting into Excel."""
    export_cols = [c for c in RESULT_COLUMNS if c in df.columns and c != "Notes"]
    # Prefer user-facing columns without Notes for clipboard paste; keep Match Status.
    preferred = [
        "Entry #",
        "Railcar ID",
        "Railcar Number",
        "Railcar Supplier",
        "Commodity",
        "Supplier's BOL",
        "Shipped QTY (NET)",
        "Quantity Alert",
        "Seal Numbers",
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
