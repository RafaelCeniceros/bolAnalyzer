"""Catalog load/save/validate for Supplier | Commodity | Shipper."""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path
from typing import BinaryIO

import pandas as pd

EXPECTED_COLUMNS = ("Supplier", "Commodity", "Shipper")
COLUMN_ALIASES = {
    "supplier": "Supplier",
    "commodity": "Commodity",
    "shipper": "Shipper",
}

DEFAULT_CACHE_PATH = Path(__file__).resolve().parent.parent / "data" / "catalog.json"


def _normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    rename: dict[str, str] = {}
    for col in df.columns:
        key = str(col).strip().lower()
        if key in COLUMN_ALIASES:
            rename[col] = COLUMN_ALIASES[key]
        elif str(col).strip() in EXPECTED_COLUMNS:
            rename[col] = str(col).strip()
    return df.rename(columns=rename)


def load_catalog(source: str | Path | BinaryIO, filename: str = "") -> pd.DataFrame:
    """Load and validate an Excel or CSV catalog."""
    suffix = Path(filename or str(getattr(source, "name", source))).suffix.lower()
    if suffix == ".csv":
        df = pd.read_csv(source, dtype=str)
    else:
        engine = "xlrd" if suffix == ".xls" else "openpyxl"
        df = pd.read_excel(source, engine=engine, dtype=str)
    df = _normalize_columns(df)

    missing = [c for c in EXPECTED_COLUMNS if c not in df.columns]
    if missing:
        # Fallback: first three columns as A/B/C
        if len(df.columns) >= 3 and all(c not in df.columns for c in EXPECTED_COLUMNS):
            df = df.iloc[:, :3].copy()
            df.columns = list(EXPECTED_COLUMNS)
        else:
            raise ValueError(
                f"El Excel debe tener columnas {list(EXPECTED_COLUMNS)}. "
                f"Faltan: {missing}. Columnas encontradas: {list(df.columns)}"
            )

    df = df[list(EXPECTED_COLUMNS)].copy()
    for col in EXPECTED_COLUMNS:
        df[col] = df[col].astype(str).str.strip()
    df = df.replace({"nan": "", "None": ""})
    df = df[(df["Supplier"] != "") | (df["Commodity"] != "") | (df["Shipper"] != "")]
    df = df.drop_duplicates().reset_index(drop=True)
    if df.empty:
        raise ValueError("El catálogo está vacío después de limpiar filas.")
    return df


def load_catalog_from_excel(source: str | Path | BinaryIO) -> pd.DataFrame:
    """Backward-compatible Excel catalog loader."""
    return load_catalog(source, filename=str(getattr(source, "name", source)))


def save_catalog(df: pd.DataFrame, path: Path | None = None) -> Path:
    path = path or DEFAULT_CACHE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    records = df[list(EXPECTED_COLUMNS)].to_dict(orient="records")
    path.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def add_catalog_record(
    df: pd.DataFrame | None, supplier: str, commodity: str, shipper: str = ""
) -> pd.DataFrame:
    """Add one canonical mapping and remove exact duplicates.

    Shipper is optional; Supplier and Commodity are required.
    """
    supplier_value = supplier.strip()
    commodity_value = commodity.strip()
    shipper_value = (shipper or "").strip()
    if not supplier_value or not commodity_value:
        raise ValueError("Supplier y Commodity son obligatorios.")
    if "?" in commodity_value:
        raise ValueError(
            "El Commodity debe confirmarse sin '?' antes de agregarlo al catálogo."
        )
    current = (
        df.copy()
        if df is not None
        else pd.DataFrame(columns=list(EXPECTED_COLUMNS))
    )
    new_row = pd.DataFrame(
        [dict(zip(EXPECTED_COLUMNS, [supplier_value, commodity_value, shipper_value]))]
    )
    return pd.concat([current, new_row], ignore_index=True).drop_duplicates().reset_index(drop=True)


def catalog_from_tracking_reference(reference: pd.DataFrame) -> pd.DataFrame:
    """Build the active catalog from unique Tracking Log supplier/commodity pairs."""
    required = ("Railcar Supplier", "Commodity")
    missing = [column for column in required if column not in reference.columns]
    if missing:
        raise ValueError(f"Faltan columnas para generar el catálogo: {missing}")

    catalog = reference[list(required)].copy()
    catalog.columns = ["Supplier", "Commodity"]
    for column in ("Supplier", "Commodity"):
        catalog[column] = (
            catalog[column]
            .fillna("")
            .astype(str)
            .str.replace(r"\s+", " ", regex=True)
            .str.strip()
        )
    invalid_supplier = catalog["Supplier"].str.casefold().isin(("", "nan", "none"))
    invalid_commodity = catalog["Commodity"].str.casefold().isin(("", "nan", "none"))
    catalog = catalog[
        ~invalid_supplier
        & ~invalid_commodity
        & ~catalog["Commodity"].str.contains("?", regex=False)
    ].copy()
    catalog["_pair"] = (
        catalog["Supplier"].str.casefold() + "\x1f" + catalog["Commodity"].str.casefold()
    )
    catalog = catalog.drop_duplicates("_pair", keep="first").drop(columns="_pair")
    catalog["Shipper"] = ""
    return catalog[list(EXPECTED_COLUMNS)].reset_index(drop=True)


def catalog_to_excel_bytes(df: pd.DataFrame) -> bytes:
    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        df[list(EXPECTED_COLUMNS)].to_excel(writer, index=False, sheet_name="Catalog")
    return buffer.getvalue()


def load_cached_catalog(path: Path | None = None) -> pd.DataFrame | None:
    path = path or DEFAULT_CACHE_PATH
    if not path.exists():
        return None
    try:
        records = json.loads(path.read_text(encoding="utf-8"))
        if not records:
            return None
        df = pd.DataFrame(records)
        missing = [c for c in EXPECTED_COLUMNS if c not in df.columns]
        if missing:
            return None
        return df[list(EXPECTED_COLUMNS)]
    except (json.JSONDecodeError, OSError, ValueError):
        return None


def clear_cached_catalog(path: Path | None = None) -> None:
    path = path or DEFAULT_CACHE_PATH
    if path.exists():
        path.unlink()


def catalog_to_prompt_text(df: pd.DataFrame) -> str:
    """Serialize catalog for LLM context."""
    lines = ["Supplier | Commodity | Shipper"]
    for _, row in df.iterrows():
        lines.append(f"{row['Supplier']} | {row['Commodity']} | {row['Shipper']}")
    return "\n".join(lines)


def suppliers_in_catalog(df: pd.DataFrame) -> list[str]:
    return sorted({s for s in df["Supplier"].tolist() if s})


def commodities_for_supplier(df: pd.DataFrame, supplier: str) -> list[str]:
    mask = df["Supplier"].str.casefold() == supplier.casefold()
    return sorted({c for c in df.loc[mask, "Commodity"].tolist() if c})


def shippers_for_supplier(df: pd.DataFrame, supplier: str) -> list[str]:
    mask = df["Supplier"].str.casefold() == supplier.casefold()
    return sorted({s for s in df.loc[mask, "Shipper"].tolist() if s})


def shippers_for_supplier_commodity(
    df: pd.DataFrame, supplier: str, commodity: str
) -> list[str]:
    mask = (df["Supplier"].str.casefold() == supplier.casefold()) & (
        df["Commodity"].str.casefold() == commodity.casefold()
    )
    return sorted({s for s in df.loc[mask, "Shipper"].tolist() if s})
