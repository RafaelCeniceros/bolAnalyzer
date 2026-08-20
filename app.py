"""Local Streamlit app for BOL PDF analysis."""

from __future__ import annotations

import json
import io
import re
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.bol_analyzer import (
    DEP_BOL_CHOICE,
    DEP_BOL_MISSING,
    DEP_CATALOG,
    DEP_DUPLICATE,
    DEP_QUANTITY,
    DEP_RAILCAR,
    DEP_SHIPPER_CHOICE,
    INTERNAL_COLUMNS,
    RESULT_COLUMNS,
    analyze_pdf_text,
    dataframe_to_excel_bytes,
    dataframe_to_tsv,
    file_dependencies,
    normalize_quantity_value,
    row_dependencies_resolved,
)
from src.catalog import (
    add_catalog_record,
    catalog_to_excel_bytes,
    clear_cached_catalog,
    load_cached_catalog,
    load_catalog,
    save_catalog,
    suppliers_in_catalog,
    commodities_for_supplier,
    shippers_for_supplier_commodity,
)
from src.llm_client import DEFAULT_MODELS, LLMClient
from src.llm_config import clear_llm_config, load_llm_config, save_llm_config
from src.missing_bols import (
    ORDER_MODES,
    STATUS_DUPLICATE,
    STATUS_NEW,
    STATUS_SOLVED,
    STATUS_STILL_MISSING,
    STATUS_TAGS,
    EntryCounter,
    augment_with_still_missing,
    classify_results,
    load_tracking_log,
    missing_report_to_excel_bytes,
    missing_report_to_tsv,
    order_index,
)
from src.pdf_extract import extract_pdf_text
from src.pdf_preview import pdf_page_count, preview_available, render_pdf_page

st.set_page_config(page_title="BOL PDF Analyzer", page_icon="📄", layout="wide")

VALIDATION_TAGS = ["needs", "ok"]

STATUS_BADGE = {
    STATUS_SOLVED: "🟢 Solved",
    STATUS_NEW: "🟡 New",
    STATUS_DUPLICATE: "🔴 Duplicate",
    STATUS_STILL_MISSING: "⚪ Still Missing",
}

REVIEW_EDIT_COLUMNS = [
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
]

TEXT = {
    "es": {
        "session": "Sesión LLM", "provider": "Proveedor", "model": "Modelo",
        "default": "Por defecto: {model}", "token": "API token",
        "token_help": "Puedes guardarla de forma segura en macOS Keychain.",
        "token_ok": "Token configurado.",
        "token_missing": "Ingresa un API token para analizar PDFs.",
        "llm_save": "Guardar / actualizar configuración",
        "llm_clear": "Borrar configuración guardada",
        "llm_saved": "Configuración guardada; la API key está en macOS Keychain.",
        "llm_cleared": "Configuración LLM guardada eliminada.",
        "llm_save_error": "No se pudo guardar la configuración: {error}",
        "cache_note": "El catálogo se cachea en `data/catalog.json` hasta que lo actualices.",
        "catalog_title": "1. Catálogo Supplier / Commodity / Shipper",
        "catalog_help": "Sube un Excel o CSV con columnas A=Supplier, B=Commodity, C=Shipper. Queda en caché hasta que lo vuelvas a subir.",
        "catalog_upload": "Archivo de catálogo", "catalog_clear": "Limpiar catálogo",
        "catalog_cleared": "Catálogo eliminado.", "catalog_loaded": "Catálogo cargado: {count} filas guardadas en caché.",
        "catalog_error": "No se pudo leer el catálogo: {error}", "catalog_active": "**Catálogo activo:** {count} filas",
        "catalog_preview": "Vista previa del catálogo", "catalog_csv": "Exportar catálogo CSV",
        "catalog_excel": "Exportar catálogo Excel", "catalog_empty": "No hay catálogo en caché. Súbelo antes de analizar PDFs.",
        "analysis_title": "2. Analizar PDFs de BOL", "missing_config": "Falta configurar: {items}.",
        "catalog_word": "catálogo", "pdf_upload": "PDF(s) de Bill of Lading",
        "missing_upload": "Tracking Log (Excel, opcional)",
        "missing_help": (
            "Calcula la lista de Missing BOLs (excluye BRENNTAG, exige \"?\" en Commodity, "
            "excluye Diverted/Duplicate) y detecta duplicados/BOLs nuevos comparando "
            "Railcar ID, Railcar #, Supplier's PO/BOL, Seals y fecha contra todo el log."
        ),
        "missing_loaded": (
            "Tracking Log cargado: {missing_count} missing BOLs de {total} filas. "
            "Próximo Entry # nuevo: {next_entry}."
        ),
        "missing_error": "No se pudo leer el Tracking Log: {error}", "analyze": "Analizar PDFs",
        "processing": "Procesando `{name}` ({current}/{total})…",
        "scanned": "`{name}` parece escaneado o sin texto extraíble ({chars} chars / {pages} páginas). La extracción puede fallar o ser incompleta en esta versión.",
        "ocr_used": "`{name}` parecía escaneado; se aplicó OCR local (Tesseract) para extraer el texto. Revisa el resultado, la calidad puede variar.",
        "ocr_unavailable": (
            "`{name}` parece escaneado y el OCR local no está disponible "
            "(instala pymupdf, pytesseract y el binario tesseract). "
            "La extracción puede fallar o ser incompleta."
        ),
        "ocr_failed": "`{name}` parece escaneado y el OCR local falló: {error}. La extracción puede fallar o ser incompleta.",
        "no_text": "Sin texto en `{name}`. Se omite.", "no_bols": "No se detectaron BOL en `{name}`.",
        "bol_count": "`{name}`: {count} BOL(s).", "pdf_error": "Error en `{name}`: {error}",
        "review_title": "3. Revisar BOLs (uno por uno)",
        "review_empty": "Analiza PDFs en la sección 2 para iniciar la revisión humana.",
        "review_progress": "Archivo {current} de {total}: `{name}`",
        "review_validated_badge": "Validado",
        "review_pending_badge": "Pendiente de validar",
        "review_page": "Página {page} / {pages}",
        "review_zoom": "Zoom",
        "review_prev_page": "Página anterior",
        "review_next_page": "Página siguiente",
        "review_zoom_out": "−",
        "review_zoom_in": "+",
        "review_preview_unavailable": "Vista previa no disponible (instala pymupdf).",
        "review_table": "Resultados preliminares de este archivo",
        "review_deps": "Pendientes por resolver",
        "review_dep_none": "Sin pendientes accionables. Confirma y valida cuando estés listo.",
        "review_dep_catalog": "Match de catálogo incompleto (unmatched/partial).",
        "review_dep_bol_choice": "Hay que elegir el Supplier's PO/BOL.",
        "review_dep_quantity": "Falta cantidad NET en LB/GAL (Quantity Alert).",
        "review_dep_railcar": "Railcar ID/Number inválido o faltante.",
        "review_dep_duplicate": "Marcado como Duplicate — confirma la alerta.",
        "review_dep_bol_missing": "Falta Supplier's BOL.",
        "review_dep_shipper_choice": "Hay varios Shippers en el catálogo; elige uno.",
        "review_shipper_title": "Elegir Shipper del catálogo",
        "review_shipper_help": "Este Supplier/Commodity tiene varios Shippers. Elige cuál aplicar.",
        "apply_shipper": "Aplicar Shipper",
        "shipper_applied": "Shipper aplicado.",
        "shipper_optional": "Shipper (opcional)",
        "review_dup_alert": "Posible duplicado: {reason}",
        "review_dup_confirm": "Confirmo que este BOL es un duplicado",
        "review_new_info": "BOL nuevo con Entry # {entry}.",
        "review_solved_info": "Resuelve un Missing BOL (Entry # {entry}).",
        "review_clear_qty": "Limpiar alerta de cantidad (ya corregí el NET)",
        "review_validate": "Validar archivo",
        "review_row_validation": "Validación guiada por BOL",
        "review_row": "BOL {row}",
        "review_supplier": "Supplier",
        "review_commodity": "Commodity",
        "review_bol_number": "BOL number",
        "review_quantity": "NET quantity",
        "review_manual_value": "Escribir otro valor",
        "review_apply_all": "Aplicar Supplier + Commodity a todos los BOLs de este archivo",
        "review_confirm_row": "Confirmar este BOL",
        "review_row_confirmed": "BOL confirmado.",
        "review_duplicate_skip": "Confirmar duplicado y omitir documento",
        "review_duplicate_skipped": "Duplicado confirmado; se avanzó al siguiente documento.",
        "review_validated_ok": "Archivo validado. Puedes guardar el PDF y pasar al siguiente.",
        "review_validate_blocked": "Resuelve los pendientes o confirma el duplicado antes de validar.",
        "review_prev_file": "Archivo anterior",
        "review_next_file": "Siguiente archivo",
        "review_next_blocked": "Valida este archivo antes de continuar.",
        "review_save_title": "Guardar PDF renombrado",
        "review_save_suffix": "Sufijo del nombre",
        "review_save_entry": "Entry # en el nombre (varios se concatenan)",
        "review_save_filename": "Nombre del archivo: `{name}`",
        "review_save_folder": "Carpeta local (opcional)",
        "review_save_folder_help": "Si indicas una ruta, además del download se copia el PDF ahí.",
        "review_save_download": "Descargar PDF renombrado",
        "review_save_to_folder": "Guardar en carpeta local",
        "review_save_folder_ok": "Guardado en `{path}`.",
        "review_save_folder_error": "No se pudo guardar en la carpeta: {error}",
        "review_complete": "Revisión completa. El reporte final está en la sección 5.",
        "review_finalize": "Generar reporte final",
        "missing_report_title": "4. Reporte de Missing BOLs",
        "missing_report_empty": "Sube el Tracking Log en la sección 2 para generar este reporte.",
        "missing_report_count": "{count} BOLs faltantes (de {total} filas del Tracking Log).",
        "missing_report_preview": "Vista previa del reporte",
        "missing_report_download_excel": "Descargar Excel (MISSING.xlsx)",
        "missing_report_copy": "Copiar al portapapeles",
        "results_title": "5. Resultados finales", "no_results": "Aún no hay resultados. Completa la revisión de archivos.",
        "results_waiting_review": "Termina de validar todos los PDFs en la sección 3 para ver el reporte final.",
        "qty_alert": "{count} BOL(s) no tienen una cantidad NET identificada en LB ni GAL. Revisa las filas marcadas en Quantity Alert.",
        "still_missing_alert": "{count} BOL(s) siguen faltando: aún no se ha encontrado su BOL.",
        "duplicate_alert": "{count} BOL(s) fueron marcados como posible Duplicate. Revísalos en Tracking Status / Notes antes de exportar.",
        "new_alert": "{count} BOL(s) fueron marcados como New con un Entry # asignado automáticamente.",
        "order_mode_label": "Ordenar por",
        "order_mode_status": "Estado (Missing → Nuevos → Duplicados)",
        "order_mode_upload": "Orden de carga",
        "order_mode_entry": "Entry #",
        "tracking_filter_label": "Filtrar por estado de seguimiento",
        "tag_still_missing": "Aún faltantes",
        "tag_solved": "Resueltos",
        "tag_new": "Nuevos",
        "tag_duplicate": "Duplicados",
        "validation_filter_label": "Filtrar por estado de validación",
        "validation_needs": "Necesitan validación (sin match de catálogo / intervención manual)",
        "validation_ok": "Ya validados (con match de catálogo)",
        "validation_alert": "{count} BOL(s) necesitan validación manual: no se pudo hacer match automático con el catálogo.",
        "bol_choice_title": "Elegir Supplier's PO/BOL",
        "bol_choice_help": "Se encontraron varias referencias posibles. Elige cuál debe usarse para este resultado.",
        "bol_result": "Resultado", "remember_supplier": "Recordar este tipo de referencia para {supplier} durante esta sesión",
        "apply_bol": "Aplicar Supplier's PO/BOL", "bol_applied": "Supplier's PO/BOL aplicado.",
        "match_title": "Completar match y guardarlo en el catálogo", "unmatched": "Resultado sin match",
        "row": "Fila {row}: {car_id} {number} — {supplier} / {commodity}",
        "save_match": "Guardar registro y aplicar al resultado",
        "match_saved": "Registro guardado en el catálogo y aplicado al resultado.",
        "download_csv": "Descargar CSV", "download_excel": "Descargar Excel",
        "copy": "Copiar al portapapeles", "copied": "Copiado (TSV). Pégalo en Excel con Cmd/Ctrl+V.",
        "copy_error": "No se pudo escribir al portapapeles ({error}). Usa el área de texto de abajo: selecciona todo y copia.",
        "tsv_manual": "TSV para copiar manualmente",
        "intro": "Analiza Bills of Lading en PDF, cruza suppliers/commodities del catálogo y exporta los resultados.",
    },
    "en": {
        "session": "LLM Session", "provider": "Provider", "model": "Model",
        "default": "Default: {model}", "token": "API token",
        "token_help": "You can store it securely in macOS Keychain.",
        "token_ok": "Token configured.",
        "token_missing": "Enter an API token to analyze PDFs.",
        "llm_save": "Save / update configuration",
        "llm_clear": "Clear saved configuration",
        "llm_saved": "Configuration saved; the API key is in macOS Keychain.",
        "llm_cleared": "Saved LLM configuration cleared.",
        "llm_save_error": "Could not save configuration: {error}",
        "cache_note": "The catalog is cached in `data/catalog.json` until you update it.",
        "catalog_title": "1. Supplier / Commodity / Shipper Catalog",
        "catalog_help": "Upload an Excel or CSV with columns A=Supplier, B=Commodity, C=Shipper. It remains cached until replaced.",
        "catalog_upload": "Catalog file", "catalog_clear": "Clear catalog",
        "catalog_cleared": "Catalog cleared.", "catalog_loaded": "Catalog loaded: {count} rows saved in cache.",
        "catalog_error": "Could not read the catalog: {error}", "catalog_active": "**Active catalog:** {count} rows",
        "catalog_preview": "Catalog preview", "catalog_csv": "Export catalog CSV",
        "catalog_excel": "Export catalog Excel", "catalog_empty": "No cached catalog. Upload one before analyzing PDFs.",
        "analysis_title": "2. Analyze BOL PDFs", "missing_config": "Missing configuration: {items}.",
        "catalog_word": "catalog", "pdf_upload": "Bill of Lading PDF(s)",
        "missing_upload": "Tracking Log (optional Excel)",
        "missing_help": (
            "Computes the Missing BOLs list (excludes BRENNTAG, requires \"?\" in Commodity, "
            "excludes Diverted/Duplicate) and detects duplicate/new BOLs by comparing "
            "Railcar ID, Railcar #, Supplier's PO/BOL, Seals and date against the whole log."
        ),
        "missing_loaded": (
            "Tracking Log loaded: {missing_count} missing BOLs out of {total} rows. "
            "Next new Entry #: {next_entry}."
        ),
        "missing_error": "Could not read the Tracking Log: {error}", "analyze": "Analyze PDFs",
        "processing": "Processing `{name}` ({current}/{total})…",
        "scanned": "`{name}` appears scanned or has no extractable text ({chars} chars / {pages} pages). Extraction may fail or be incomplete.",
        "ocr_used": "`{name}` looked scanned; local OCR (Tesseract) was applied to extract the text. Please review the result, quality may vary.",
        "ocr_unavailable": (
            "`{name}` appears scanned and local OCR is not available "
            "(install pymupdf, pytesseract, and the tesseract binary). "
            "Extraction may fail or be incomplete."
        ),
        "ocr_failed": "`{name}` appears scanned and local OCR failed: {error}. Extraction may fail or be incomplete.",
        "no_text": "No text found in `{name}`. Skipped.", "no_bols": "No BOLs detected in `{name}`.",
        "bol_count": "`{name}`: {count} BOL(s).", "pdf_error": "Error in `{name}`: {error}",
        "review_title": "3. Review BOLs (one by one)",
        "review_empty": "Analyze PDFs in section 2 to start the human review.",
        "review_progress": "File {current} of {total}: `{name}`",
        "review_validated_badge": "Validated",
        "review_pending_badge": "Pending validation",
        "review_page": "Page {page} / {pages}",
        "review_zoom": "Zoom",
        "review_prev_page": "Previous page",
        "review_next_page": "Next page",
        "review_zoom_out": "−",
        "review_zoom_in": "+",
        "review_preview_unavailable": "Preview unavailable (install pymupdf).",
        "review_table": "Preliminary results for this file",
        "review_deps": "Open dependencies",
        "review_dep_none": "No actionable dependencies. Confirm and validate when ready.",
        "review_dep_catalog": "Incomplete catalog match (unmatched/partial).",
        "review_dep_bol_choice": "Supplier's PO/BOL choice required.",
        "review_dep_quantity": "Missing NET quantity in LB/GAL (Quantity Alert).",
        "review_dep_railcar": "Invalid or missing Railcar ID/Number.",
        "review_dep_duplicate": "Flagged as Duplicate — confirm the alert.",
        "review_dep_bol_missing": "Missing Supplier's BOL.",
        "review_dep_shipper_choice": "Multiple catalog Shippers found; choose one.",
        "review_shipper_title": "Choose catalog Shipper",
        "review_shipper_help": "This Supplier/Commodity has multiple Shippers. Choose which one to apply.",
        "apply_shipper": "Apply Shipper",
        "shipper_applied": "Shipper applied.",
        "shipper_optional": "Shipper (optional)",
        "review_dup_alert": "Possible duplicate: {reason}",
        "review_dup_confirm": "I confirm this BOL is a duplicate",
        "review_new_info": "New BOL with Entry # {entry}.",
        "review_solved_info": "Solves a Missing BOL (Entry # {entry}).",
        "review_clear_qty": "Clear quantity alert (I fixed the NET value)",
        "review_validate": "Validate file",
        "review_row_validation": "Guided validation by BOL",
        "review_row": "BOL {row}",
        "review_supplier": "Supplier",
        "review_commodity": "Commodity",
        "review_bol_number": "BOL number",
        "review_quantity": "NET quantity",
        "review_manual_value": "Enter another value",
        "review_apply_all": "Apply Supplier + Commodity to all BOLs in this file",
        "review_confirm_row": "Confirm this BOL",
        "review_row_confirmed": "BOL confirmed.",
        "review_duplicate_skip": "Confirm duplicate and skip document",
        "review_duplicate_skipped": "Duplicate confirmed; advanced to the next document.",
        "review_validated_ok": "File validated. You can save the PDF and move to the next file.",
        "review_validate_blocked": "Resolve open dependencies or confirm the duplicate before validating.",
        "review_prev_file": "Previous file",
        "review_next_file": "Next file",
        "review_next_blocked": "Validate this file before continuing.",
        "review_save_title": "Save renamed PDF",
        "review_save_suffix": "Filename suffix",
        "review_save_entry": "Entry # in filename (multiple are concatenated)",
        "review_save_filename": "Filename: `{name}`",
        "review_save_folder": "Local folder (optional)",
        "review_save_folder_help": "If set, the PDF is also copied there in addition to download.",
        "review_save_download": "Download renamed PDF",
        "review_save_to_folder": "Save to local folder",
        "review_save_folder_ok": "Saved to `{path}`.",
        "review_save_folder_error": "Could not save to folder: {error}",
        "review_complete": "Review complete. The final report is in section 5.",
        "review_finalize": "Generate final report",
        "missing_report_title": "4. Missing BOLs Report",
        "missing_report_empty": "Upload the Tracking Log in section 2 to generate this report.",
        "missing_report_count": "{count} missing BOLs (out of {total} Tracking Log rows).",
        "missing_report_preview": "Report preview",
        "missing_report_download_excel": "Download Excel (MISSING.xlsx)",
        "missing_report_copy": "Copy to clipboard",
        "results_title": "5. Final results", "no_results": "No results yet. Complete the file review.",
        "results_waiting_review": "Finish validating all PDFs in section 3 to see the final report.",
        "qty_alert": "{count} BOL(s) do not have a NET quantity identified in LB or GAL. Review rows marked in Quantity Alert.",
        "still_missing_alert": "{count} BOL(s) are still missing: no matching BOL has been found yet.",
        "duplicate_alert": "{count} BOL(s) were flagged as possible Duplicate. Review them in Tracking Status / Notes before exporting.",
        "new_alert": "{count} BOL(s) were flagged as New with an automatically assigned Entry #.",
        "order_mode_label": "Order by",
        "order_mode_status": "Status (Missing → New → Duplicates)",
        "order_mode_upload": "Upload order",
        "order_mode_entry": "Entry #",
        "tracking_filter_label": "Filter by tracking status",
        "tag_still_missing": "Still Missing",
        "tag_solved": "Solved",
        "tag_new": "New",
        "tag_duplicate": "Duplicates",
        "validation_filter_label": "Filter by validation status",
        "validation_needs": "Needs validation (no catalog match / manual intervention)",
        "validation_ok": "Already validated (catalog match found)",
        "validation_alert": "{count} BOL(s) need manual validation: no automatic catalog match was found.",
        "bol_choice_title": "Choose Supplier's PO/BOL",
        "bol_choice_help": "Several possible references were found. Choose which one should be used for this result.",
        "bol_result": "Result", "remember_supplier": "Remember this reference type for {supplier} during this session",
        "apply_bol": "Apply Supplier's PO/BOL", "bol_applied": "Supplier's PO/BOL applied.",
        "match_title": "Complete match and save to catalog", "unmatched": "Unmatched result",
        "row": "Row {row}: {car_id} {number} — {supplier} / {commodity}",
        "save_match": "Save record and apply to result",
        "match_saved": "Record saved to the catalog and applied to the result.",
        "download_csv": "Download CSV", "download_excel": "Download Excel",
        "copy": "Copy to clipboard", "copied": "Copied (TSV). Paste into Excel with Cmd/Ctrl+V.",
        "copy_error": "Could not write to the clipboard ({error}). Use the text area below: select all and copy.",
        "tsv_manual": "TSV for manual copy",
        "intro": "Analyze Bills of Lading PDFs, match suppliers/commodities against the catalog, and export results.",
    },
}


def t(key: str, **values: object) -> str:
    language = st.session_state.get("language", "es")
    return TEXT[language][key].format(**values)


def init_state() -> None:
    needs_saved_llm = any(
        key not in st.session_state for key in ("api_key", "provider", "model")
    )
    saved_llm = load_llm_config() if needs_saved_llm else None
    if "language" not in st.session_state:
        st.session_state.language = "es"
    if "api_key" not in st.session_state:
        st.session_state.api_key = saved_llm.api_key if saved_llm else ""
    if "provider" not in st.session_state:
        st.session_state.provider = saved_llm.provider if saved_llm else "claude"
    if "model" not in st.session_state:
        st.session_state.model = (
            (saved_llm.model if saved_llm else "")
            or DEFAULT_MODELS[st.session_state.provider]
        )
    if "catalog" not in st.session_state:
        cached = load_cached_catalog()
        st.session_state.catalog = cached
    if "results" not in st.session_state:
        st.session_state.results = pd.DataFrame(columns=RESULT_COLUMNS)
    if "clipboard_tsv" not in st.session_state:
        st.session_state.clipboard_tsv = ""
    if "show_tsv_fallback" not in st.session_state:
        st.session_state.show_tsv_fallback = False
    if "tracking_log" not in st.session_state:
        st.session_state.tracking_log = None
    if "bol_preferences" not in st.session_state:
        st.session_state.bol_preferences = {}
    if "results_version" not in st.session_state:
        st.session_state.results_version = 0
    if "missing_report_tsv_fallback" not in st.session_state:
        st.session_state.missing_report_tsv_fallback = False
    if "missing_report_clipboard_tsv" not in st.session_state:
        st.session_state.missing_report_clipboard_tsv = ""
    if "review_queue" not in st.session_state:
        st.session_state.review_queue = []
    if "review_index" not in st.session_state:
        st.session_state.review_index = 0
    if "review_results" not in st.session_state:
        st.session_state.review_results = {}
    if "review_validated" not in st.session_state:
        st.session_state.review_validated = set()
    if "review_complete" not in st.session_state:
        st.session_state.review_complete = False
    if "save_folder" not in st.session_state:
        st.session_state.save_folder = ""
    if "review_page" not in st.session_state:
        st.session_state.review_page = 0
    if "review_zoom" not in st.session_state:
        st.session_state.review_zoom = 1.5
    if "review_dup_confirmed" not in st.session_state:
        st.session_state.review_dup_confirmed = {}
    if "pending_files" not in st.session_state:
        st.session_state.pending_files = []
    if "pending_file_index" not in st.session_state:
        st.session_state.pending_file_index = 0
    if "pipeline_status" not in st.session_state:
        st.session_state.pipeline_status = "idle"
    if "entry_counter" not in st.session_state:
        st.session_state.entry_counter = None
    if "next_upload_order" not in st.session_state:
        st.session_state.next_upload_order = 0
    if "review_confirmed_rows" not in st.session_state:
        st.session_state.review_confirmed_rows = {}


@st.cache_data(show_spinner=False)
def _cached_render_page(pdf_bytes: bytes, page_index: int, zoom: float) -> bytes:
    return render_pdf_page(pdf_bytes, page_index, zoom)


def _status_badge_column(df: pd.DataFrame) -> pd.DataFrame:
    display = df.copy()
    if "Tracking Status" in display.columns:
        display.insert(
            0,
            "●",
            display["Tracking Status"].map(
                lambda value: STATUS_BADGE.get(str(value), str(value) or "—")
            ),
        )
    return display


def _renamed_pdf_filename(entries: str | list[str], suffix: str) -> str:
    """Build `{Entry#} BOL.pdf` or `{Entry#}, {Entry#} BOL COA.pdf`."""
    if isinstance(entries, str):
        parts = [p.strip() for p in entries.split(",") if p.strip()]
    else:
        parts = [str(p).strip() for p in entries if str(p).strip()]
    # Keep digits/letters/dots/hyphens per entry; join with ", " as requested.
    safe_parts: list[str] = []
    for part in parts:
        cleaned = re.sub(r"[^\w.\-]+", "", part) or part
        safe_parts.append(cleaned)
    entry_label = ", ".join(safe_parts) if safe_parts else "Entry"
    safe_suffix = "BOL COA" if suffix == "BOL COA" else "BOL"
    return f"{entry_label} {safe_suffix}.pdf"


def finalize_review_results() -> None:
    parts: list[pd.DataFrame] = []
    for item in st.session_state.review_queue:
        name = item["source_file"]
        frame = st.session_state.review_results.get(name)
        if frame is not None and not frame.empty:
            parts.append(frame)
    combined = (
        pd.concat(parts, ignore_index=True)
        if parts
        else pd.DataFrame(columns=RESULT_COLUMNS)
    )
    combined = augment_with_still_missing(combined, st.session_state.tracking_log)
    st.session_state.results = combined
    st.session_state.results_version += 1
    st.session_state.review_complete = True
    st.session_state.show_tsv_fallback = False
    st.session_state.clipboard_tsv = ""


def _current_review_item() -> dict | None:
    queue = st.session_state.review_queue
    if not queue:
        return None
    index = int(st.session_state.review_index)
    if index < 0 or index >= len(queue):
        return None
    return queue[index]


def _store_current_review_df(edited: pd.DataFrame) -> None:
    item = _current_review_item()
    if item is None:
        return
    st.session_state.review_results[item["source_file"]] = edited.reset_index(drop=True)


def render_sidebar() -> None:
    with st.sidebar:
        english = st.toggle(
            "Español / English",
            value=st.session_state.language == "en",
            key="language_toggle",
        )
        st.session_state.language = "en" if english else "es"
        st.header(t("session"))
        provider_label = st.selectbox(
            t("provider"),
            options=["Claude", "GPT"],
            index=0 if st.session_state.provider == "claude" else 1,
        )
        provider = "claude" if provider_label == "Claude" else "gpt"
        if provider != st.session_state.provider:
            st.session_state.provider = provider
            st.session_state.model = DEFAULT_MODELS[provider]
        else:
            st.session_state.provider = provider

        default_model = DEFAULT_MODELS[provider]
        model = st.text_input(
            t("model"),
            value=st.session_state.model or default_model,
            help=t("default", model=default_model),
        )
        st.session_state.model = model.strip() or default_model

        api_key = st.text_input(
            t("token"),
            value=st.session_state.api_key,
            type="password",
            help=t("token_help"),
        )
        st.session_state.api_key = api_key

        if st.session_state.api_key:
            st.success(t("token_ok"))
        else:
            st.warning(t("token_missing"))

        save_col, clear_col = st.columns(2)
        with save_col:
            if st.button(t("llm_save"), use_container_width=True):
                try:
                    save_llm_config(
                        st.session_state.provider,
                        st.session_state.model,
                        st.session_state.api_key,
                    )
                    st.success(t("llm_saved"))
                except Exception as exc:  # noqa: BLE001
                    st.error(t("llm_save_error", error=exc))
        with clear_col:
            if st.button(t("llm_clear"), use_container_width=True):
                clear_llm_config()
                st.session_state.api_key = ""
                st.session_state.provider = "claude"
                st.session_state.model = DEFAULT_MODELS["claude"]
                st.success(t("llm_cleared"))
                st.rerun()

        st.divider()
        st.caption(t("cache_note"))


def render_catalog_section() -> None:
    st.subheader(t("catalog_title"))
    st.caption(t("catalog_help"))

    col_a, col_b = st.columns([3, 1])
    with col_a:
        catalog_file = st.file_uploader(
            t("catalog_upload"),
            type=["xlsx", "xls", "csv"],
            key="catalog_uploader",
        )
    with col_b:
        st.write("")
        st.write("")
        if st.button(t("catalog_clear"), use_container_width=True):
            clear_cached_catalog()
            st.session_state.catalog = None
            st.success(t("catalog_cleared"))
            st.rerun()

    if catalog_file is not None:
        try:
            catalog_file.seek(0)
            df = load_catalog(catalog_file, catalog_file.name)
            save_catalog(df)
            st.session_state.catalog = df
            st.success(t("catalog_loaded", count=len(df)))
        except Exception as exc:  # noqa: BLE001
            st.error(t("catalog_error", error=exc))

    catalog = st.session_state.catalog
    if catalog is not None and not catalog.empty:
        st.write(t("catalog_active", count=len(catalog)))
        with st.expander(t("catalog_preview"), expanded=False):
            st.dataframe(catalog, use_container_width=True)
        csv_data = catalog.to_csv(index=False).encode("utf-8-sig")
        xlsx_data = catalog_to_excel_bytes(catalog)
        export_a, export_b = st.columns(2)
        with export_a:
            st.download_button(
                t("catalog_csv"),
                data=csv_data,
                file_name="bol_catalog.csv",
                mime="text/csv",
                use_container_width=True,
            )
        with export_b:
            st.download_button(
                t("catalog_excel"),
                data=xlsx_data,
                file_name="bol_catalog.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True,
            )
    else:
        st.info(t("catalog_empty"))


def analyze_next_pending_file() -> bool:
    """Analyze exactly the next pending PDF using the latest catalog/config."""
    pending = st.session_state.pending_files
    while st.session_state.pending_file_index < len(pending):
        index = int(st.session_state.pending_file_index)
        item = pending[index]
        st.session_state.pipeline_status = "analyzing"
        try:
            with st.spinner(
                t(
                    "processing",
                    name=item["source_file"],
                    current=index + 1,
                    total=len(pending),
                )
            ):
                pdf_bytes = item["pdf_bytes"]
                extraction = extract_pdf_text(io.BytesIO(pdf_bytes))
                if extraction.ocr_used:
                    st.info(t("ocr_used", name=item["source_file"]))
                if not extraction.text.strip():
                    st.error(t("no_text", name=item["source_file"]))
                    st.session_state.pending_file_index += 1
                    continue

                client = LLMClient(
                    provider=st.session_state.provider,
                    api_key=st.session_state.api_key,
                    model=st.session_state.model,
                )
                frame = analyze_pdf_text(
                    client=client,
                    pdf_text=extraction.text,
                    catalog=st.session_state.catalog,
                    source_file=item["source_file"],
                    bol_preferences=st.session_state.bol_preferences,
                )
                frame = classify_results(
                    frame,
                    st.session_state.tracking_log,
                    extraction.text,
                    st.session_state.entry_counter,
                )
                if frame.empty:
                    st.warning(t("no_bols", name=item["source_file"]))
                    st.session_state.pending_file_index += 1
                    continue

                frame = frame.copy()
                start = int(st.session_state.next_upload_order)
                frame["_Upload Order"] = range(start, start + len(frame))
                st.session_state.next_upload_order = start + len(frame)
                try:
                    page_count = pdf_page_count(pdf_bytes)
                except Exception:  # noqa: BLE001
                    page_count = max(extraction.page_count, 1)
                review_item = {
                    "source_file": item["source_file"],
                    "pdf_bytes": pdf_bytes,
                    "page_count": page_count,
                }
                st.session_state.review_queue.append(review_item)
                st.session_state.review_results[item["source_file"]] = frame.reset_index(
                    drop=True
                )
                st.session_state.review_index = len(st.session_state.review_queue) - 1
                st.session_state.pending_file_index += 1
                st.session_state.pipeline_status = "reviewing"
                st.session_state.review_page = 0
                st.session_state.results_version += 1
                return True
        except Exception as exc:  # noqa: BLE001
            st.error(t("pdf_error", name=item["source_file"], error=exc))
            st.session_state.pending_file_index += 1

    st.session_state.pipeline_status = "ready_to_finalize"
    return False


def complete_current_file(source_file: str) -> None:
    """Mark the current file complete, then analyze the next pending PDF."""
    st.session_state.review_validated.add(source_file)
    if st.session_state.pending_file_index < len(st.session_state.pending_files):
        analyze_next_pending_file()
    else:
        st.session_state.pipeline_status = "ready_to_finalize"


def render_analysis_section() -> None:
    st.subheader(t("analysis_title"))
    catalog = st.session_state.catalog
    api_ready = bool(st.session_state.api_key)
    catalog_ready = catalog is not None and not catalog.empty

    if not api_ready or not catalog_ready:
        missing = []
        if not api_ready:
            missing.append("API token")
        if not catalog_ready:
            missing.append(t("catalog_word"))
        st.warning(t("missing_config", items=", ".join(missing)))

    pdf_files = st.file_uploader(
        t("pdf_upload"),
        type=["pdf"],
        accept_multiple_files=True,
        key="pdf_uploader",
    )

    missing_file = st.file_uploader(
        t("missing_upload"),
        type=["xlsx", "xls"],
        key="tracking_log_uploader",
        help=t("missing_help"),
    )
    if missing_file is not None:
        try:
            missing_file.seek(0)
            tracking_log = load_tracking_log(missing_file)
            st.session_state.tracking_log = tracking_log
            st.caption(t(
                "missing_loaded",
                missing_count=len(tracking_log.missing),
                total=len(tracking_log.reference),
                next_entry=int(tracking_log.max_entry) + 1,
            ))
        except Exception as exc:  # noqa: BLE001
            st.session_state.tracking_log = None
            st.error(t("missing_error", error=exc))

    if st.button(
        t("analyze"),
        type="primary",
        disabled=not (api_ready and catalog_ready and pdf_files),
    ):
        tracking_log = st.session_state.tracking_log
        pending_files = []
        for pdf in pdf_files:
            pdf.seek(0)
            pending_files.append(
                {"source_file": pdf.name, "pdf_bytes": pdf.read()}
            )
        st.session_state.pending_files = pending_files
        st.session_state.pending_file_index = 0
        st.session_state.pipeline_status = "idle"
        st.session_state.entry_counter = EntryCounter(
            tracking_log.max_entry if tracking_log else 0.0
        )
        st.session_state.next_upload_order = 0
        st.session_state.review_queue = []
        st.session_state.review_results = {}
        st.session_state.review_validated = set()
        st.session_state.review_confirmed_rows = {}
        st.session_state.review_index = 0
        st.session_state.review_page = 0
        st.session_state.review_zoom = 1.5
        st.session_state.review_dup_confirmed = {}
        st.session_state.review_complete = False
        st.session_state.results = pd.DataFrame(columns=RESULT_COLUMNS)
        st.session_state.results_version += 1
        st.session_state.show_tsv_fallback = False
        st.session_state.clipboard_tsv = ""
        if analyze_next_pending_file():
            st.rerun()


def _preview_safe(df: pd.DataFrame) -> pd.DataFrame:
    """Stringify datetime cells so mixed-type columns render without Arrow errors."""

    def _fmt(value: object) -> object:
        if isinstance(value, (datetime, pd.Timestamp)):
            return value.strftime("%m/%d/%y")
        return value

    return df.map(_fmt) if hasattr(df, "map") else df.applymap(_fmt)


def _dep_label(code: str) -> str:
    mapping = {
        DEP_CATALOG: "review_dep_catalog",
        DEP_BOL_CHOICE: "review_dep_bol_choice",
        DEP_QUANTITY: "review_dep_quantity",
        DEP_RAILCAR: "review_dep_railcar",
        DEP_DUPLICATE: "review_dep_duplicate",
        DEP_BOL_MISSING: "review_dep_bol_missing",
        DEP_SHIPPER_CHOICE: "review_dep_shipper_choice",
    }
    key = mapping.get(code)
    return t(key) if key else code


def _load_json_options(value: object) -> list[dict]:
    try:
        options = json.loads(str(value or "[]"))
    except (json.JSONDecodeError, TypeError):
        return []
    return [option for option in options if isinstance(option, dict)]


def render_guided_validation(source_file: str, edited: pd.DataFrame) -> pd.DataFrame:
    """Render required field confirmation for every non-duplicate BOL row."""
    st.markdown(f"**{t('review_row_validation')}**")
    confirmed = set(st.session_state.review_confirmed_rows.get(source_file, []))
    catalog = st.session_state.catalog
    catalog_suppliers = suppliers_in_catalog(catalog)

    for idx, row in edited.iterrows():
        if str(row.get("Tracking Status") or "") == STATUS_DUPLICATE:
            continue
        is_confirmed = int(idx) in confirmed
        with st.expander(
            t("review_row", row=int(idx) + 1),
            expanded=not is_confirmed,
        ):
            current_supplier = str(row.get("Railcar Supplier") or "").strip()
            supplier_options = list(
                dict.fromkeys(
                    ([current_supplier] if current_supplier else [])
                    + catalog_suppliers
                )
            )
            supplier = st.selectbox(
                t("review_supplier"),
                supplier_options,
                index=0,
                accept_new_options=True,
                key=f"guided_supplier_{source_file}_{idx}",
            ) or ""

            commodity_options = commodities_for_supplier(catalog, supplier)
            current_commodity = str(row.get("Commodity") or "").strip()
            commodity_values = list(
                dict.fromkeys(
                    ([current_commodity] if current_commodity else [])
                    + commodity_options
                )
            )
            commodity = st.selectbox(
                t("review_commodity"),
                commodity_values,
                index=0,
                accept_new_options=True,
                key=f"guided_commodity_{source_file}_{idx}_{supplier}",
            ) or ""

            bol_options = _load_json_options(row.get("_BOL Options"))
            current_bol = str(row.get("Supplier's BOL") or "").strip()
            bol_values = list(
                dict.fromkeys(
                    ([current_bol] if current_bol else [])
                    + [str(option.get("value") or "") for option in bol_options]
                )
            )
            bol_values = [value for value in bol_values if value]
            bol_number = st.selectbox(
                t("review_bol_number"),
                bol_values,
                index=0,
                accept_new_options=True,
                key=f"guided_bol_{source_file}_{idx}",
            ) or ""

            quantity_options = _load_json_options(row.get("_Quantity Options"))
            quantity_labels: list[str] = []
            quantity_by_label: dict[str, str] = {}
            for option in quantity_options:
                value = str(option.get("value") or "").strip()
                unit = str(option.get("unit") or "").strip()
                context = str(option.get("label") or "").strip()
                if not value:
                    continue
                label = f"{value} {unit}".strip()
                if context:
                    label += f" — {context}"
                quantity_labels.append(label)
                quantity_by_label[label] = value
            current_quantity = str(row.get("Shipped QTY (NET)") or "").strip()
            if current_quantity and current_quantity not in quantity_by_label.values():
                quantity_labels.insert(0, current_quantity)
                quantity_by_label[current_quantity] = current_quantity
            quantity_choice = st.selectbox(
                t("review_quantity"),
                list(dict.fromkeys(quantity_labels)),
                index=0,
                accept_new_options=True,
                key=f"guided_quantity_{source_file}_{idx}",
            ) or ""
            apply_all = st.checkbox(
                t("review_apply_all"),
                key=f"guided_apply_all_{source_file}_{idx}",
            )

            if st.button(
                t("review_confirm_row"),
                type="primary",
                key=f"guided_confirm_{source_file}_{idx}",
            ):
                quantity = normalize_quantity_value(
                    quantity_by_label.get(quantity_choice, quantity_choice)
                )
                if not all(
                    str(value).strip()
                    for value in (supplier, commodity, bol_number, quantity)
                ):
                    st.error(t("review_validate_blocked"))
                else:
                    shipper = str(row.get("Shipper") or "").strip()
                    updated_catalog = add_catalog_record(
                        catalog, supplier, commodity, shipper
                    )
                    save_catalog(updated_catalog)
                    st.session_state.catalog = updated_catalog
                    catalog = updated_catalog

                    target_indices = (
                        [
                            other_idx
                            for other_idx, other in edited.iterrows()
                            if str(other.get("Tracking Status") or "")
                            != STATUS_DUPLICATE
                        ]
                        if apply_all
                        else [idx]
                    )
                    pair_shippers = shippers_for_supplier_commodity(
                        catalog, supplier, commodity
                    )
                    for target_idx in target_indices:
                        edited.at[target_idx, "Railcar Supplier"] = supplier
                        edited.at[target_idx, "Commodity"] = commodity
                        edited.at[target_idx, "Match Status"] = "matched"
                        if len(pair_shippers) == 1:
                            edited.at[target_idx, "Shipper"] = pair_shippers[0]
                            edited.at[
                                target_idx, "_Shipper Choice Required"
                            ] = False
                        elif len(pair_shippers) > 1 and not str(
                            edited.at[target_idx, "Shipper"]
                        ).strip():
                            edited.at[
                                target_idx, "_Shipper Choice Required"
                            ] = True

                    edited.at[idx, "Supplier's BOL"] = str(bol_number).strip()
                    edited.at[idx, "Shipped QTY (NET)"] = quantity
                    edited.at[idx, "Quantity Alert"] = ""
                    edited.at[idx, "_BOL Choice Required"] = False
                    edited.at[idx, "_Quantity Choice Required"] = False
                    confirmed.add(int(idx))
                    st.session_state.review_confirmed_rows[source_file] = sorted(
                        confirmed
                    )
                    _store_current_review_df(edited)
                    st.success(t("review_row_confirmed"))
                    st.rerun()
            if is_confirmed:
                st.success(t("review_row_confirmed"))
    return edited


def render_review_section() -> None:
    st.subheader(t("review_title"))
    queue = st.session_state.review_queue
    if not queue:
        st.caption(t("review_empty"))
        return

    if st.session_state.review_complete:
        st.success(t("review_complete"))
        return

    all_validated = (
        st.session_state.pipeline_status == "ready_to_finalize"
        and len(st.session_state.review_validated) >= len(queue)
    )
    if all_validated:
        st.success(t("review_complete"))
        if st.button(t("review_finalize"), type="primary", key="finalize_review_btn"):
            finalize_review_results()
            st.rerun()
        st.divider()

    item = _current_review_item()
    if item is None:
        st.caption(t("review_empty"))
        return

    source_file = item["source_file"]
    pdf_bytes = item["pdf_bytes"]
    page_count = max(int(item.get("page_count") or 1), 1)
    index = int(st.session_state.review_index)
    validated = source_file in st.session_state.review_validated

    st.write(
        t(
            "review_progress",
            current=index + 1,
            total=len(st.session_state.pending_files) or len(queue),
            name=source_file,
        )
    )
    if validated:
        st.success(t("review_validated_badge"))
    else:
        st.warning(t("review_pending_badge"))

    left, right = st.columns([0.55, 0.45], gap="large")

    with left:
        page = int(st.session_state.review_page)
        page = max(0, min(page, page_count - 1))
        st.session_state.review_page = page
        zoom = float(st.session_state.review_zoom)

        ctrl1, ctrl2, ctrl3, ctrl4 = st.columns(4)
        with ctrl1:
            if st.button(t("review_prev_page"), use_container_width=True, disabled=page <= 0):
                st.session_state.review_page = page - 1
                st.rerun()
        with ctrl2:
            if st.button(
                t("review_next_page"),
                use_container_width=True,
                disabled=page >= page_count - 1,
            ):
                st.session_state.review_page = page + 1
                st.rerun()
        with ctrl3:
            if st.button(t("review_zoom_out"), use_container_width=True):
                st.session_state.review_zoom = max(0.5, zoom - 0.25)
                st.rerun()
        with ctrl4:
            if st.button(t("review_zoom_in"), use_container_width=True):
                st.session_state.review_zoom = min(4.0, zoom + 0.25)
                st.rerun()

        st.caption(
            t("review_page", page=page + 1, pages=page_count)
            + f" · {t('review_zoom')}: {zoom:.2f}x"
        )

        if not preview_available():
            st.warning(t("review_preview_unavailable"))
        else:
            try:
                png = _cached_render_page(pdf_bytes, page, zoom)
                st.image(png, use_container_width=True)
            except Exception as exc:  # noqa: BLE001
                st.error(str(exc))

    with right:
        frame = st.session_state.review_results.get(source_file)
        if frame is None or frame.empty:
            st.info(t("no_bols", name=source_file))
            return

        for column in RESULT_COLUMNS:
            if column not in frame.columns:
                if column in (
                    "_BOL Choice Required",
                    "_Quantity Choice Required",
                    "_Shipper Choice Required",
                ):
                    frame[column] = False
                elif column == "_Upload Order":
                    frame[column] = 0
                else:
                    frame[column] = ""

        display_cols = [c for c in REVIEW_EDIT_COLUMNS if c in frame.columns]
        edited_view = st.data_editor(
            _status_badge_column(frame[display_cols]),
            use_container_width=True,
            num_rows="fixed",
            key=f"review_editor_{source_file}_{st.session_state.results_version}",
            disabled=["●", "Tracking Status", "Duplicate Reason", "Match Status", "Quantity Alert"],
        )
        # Merge edited user-facing cells back into the full frame.
        edited = frame.copy()
        for col in display_cols:
            if col in edited_view.columns:
                edited[col] = list(edited_view[col])
        if "_Shipper Choice Required" in edited.columns and "Shipper" in edited.columns:
            for idx in edited.index:
                if bool(edited.at[idx, "_Shipper Choice Required"]) and str(
                    edited.at[idx, "Shipper"]
                ).strip():
                    edited.at[idx, "_Shipper Choice Required"] = False
        _store_current_review_df(edited)
        edited = render_guided_validation(source_file, edited)

        st.markdown(f"**{t('review_deps')}**")
        all_deps: set[str] = set()
        for _, row in edited.iterrows():
            all_deps.update(file_dependencies(row))
        actionable = sorted(d for d in all_deps if d != DEP_DUPLICATE)
        if not actionable and DEP_DUPLICATE not in all_deps:
            st.caption(t("review_dep_none"))
        else:
            for code in actionable + ([DEP_DUPLICATE] if DEP_DUPLICATE in all_deps else []):
                st.write(f"- {_dep_label(code)}")

        # Status info / duplicate confirm
        for _, row in edited.iterrows():
            status = str(row.get("Tracking Status") or "")
            entry = str(row.get("Entry #") or "")
            if status == STATUS_DUPLICATE:
                reason = str(row.get("Duplicate Reason") or row.get("Notes") or "")
                st.error(t("review_dup_alert", reason=reason or "—"))
            elif status == STATUS_NEW:
                st.info(t("review_new_info", entry=entry or "—"))
            elif status == STATUS_SOLVED:
                st.success(t("review_solved_info", entry=entry or "—"))

        dup_rows = [
            idx
            for idx, row in edited.iterrows()
            if str(row.get("Tracking Status") or "") == STATUS_DUPLICATE
        ]
        dup_confirmed = True
        if dup_rows:
            confirm_key = f"dup_confirm_{source_file}"
            confirmed = st.checkbox(
                t("review_dup_confirm"),
                value=bool(st.session_state.review_dup_confirmed.get(source_file)),
                key=confirm_key,
            )
            st.session_state.review_dup_confirmed[source_file] = confirmed
            dup_confirmed = confirmed

        all_duplicate = len(dup_rows) == len(edited)
        if all_duplicate and not validated:
            if st.button(
                t("review_duplicate_skip"),
                type="primary",
                key=f"duplicate_skip_{source_file}",
            ):
                _store_current_review_df(edited)
                st.session_state.review_dup_confirmed[source_file] = True
                complete_current_file(source_file)
                st.success(t("review_duplicate_skipped"))
                st.rerun()

        # Shipper choice when multiple catalog options exist
        if "_Shipper Choice Required" not in edited.columns:
            edited["_Shipper Choice Required"] = False
        shipper_choice_indices = [
            index
            for index, value in edited["_Shipper Choice Required"].items()
            if bool(value)
        ]
        if shipper_choice_indices:
            with st.expander(t("review_shipper_title"), expanded=True):
                st.caption(t("review_shipper_help"))
                shipper_row = st.selectbox(
                    t("bol_result"),
                    shipper_choice_indices,
                    format_func=lambda i: t(
                        "row",
                        row=i + 1,
                        car_id=edited.at[i, "Railcar ID"],
                        number=edited.at[i, "Railcar Number"],
                        supplier=edited.at[i, "Railcar Supplier"],
                        commodity=edited.at[i, "Commodity"],
                    ),
                    key=f"review_shipper_choice_row_{source_file}",
                )
                options = shippers_for_supplier_commodity(
                    st.session_state.catalog,
                    str(edited.at[shipper_row, "Railcar Supplier"]),
                    str(edited.at[shipper_row, "Commodity"]),
                )
                if options:
                    with st.form(f"review_shipper_choice_{source_file}"):
                        chosen_shipper = st.selectbox(
                            t("shipper_optional"), options
                        )
                        apply_shipper = st.form_submit_button(
                            t("apply_shipper"), type="primary"
                        )
                    if apply_shipper:
                        edited.at[shipper_row, "Shipper"] = chosen_shipper
                        edited.at[shipper_row, "_Shipper Choice Required"] = False
                        _store_current_review_df(edited)
                        st.success(t("shipper_applied"))
                        st.rerun()

        non_duplicate_indices = [
            int(idx)
            for idx, row in edited.iterrows()
            if str(row.get("Tracking Status") or "") != STATUS_DUPLICATE
        ]
        confirmed_rows = set(
            st.session_state.review_confirmed_rows.get(source_file, [])
        )
        rows_confirmed = all(idx in confirmed_rows for idx in non_duplicate_indices)
        deps_ok = all(
            row_dependencies_resolved(row)
            for _, row in edited.iterrows()
            if str(row.get("Tracking Status") or "") != STATUS_DUPLICATE
        )
        can_validate = (
            deps_ok and rows_confirmed and dup_confirmed and not validated
        )

        if st.button(
            t("review_validate"),
            type="primary",
            disabled=not can_validate,
            key=f"validate_{source_file}",
        ):
            _store_current_review_df(edited)
            complete_current_file(source_file)
            st.success(t("review_validated_ok"))
            st.rerun()
        elif not validated and not can_validate:
            st.caption(t("review_validate_blocked"))
        elif validated:
            st.success(t("review_validated_ok"))

        # Save renamed PDF — concatenate all Entry # when the file has multiple BOLs
        st.markdown(f"**{t('review_save_title')}**")
        entry_parts = [
            str(v).strip()
            for v in edited["Entry #"].tolist()
            if str(v).strip()
        ] or ["0"]
        # Preserve first-seen order, drop duplicates
        seen: set[str] = set()
        unique_entries: list[str] = []
        for entry in entry_parts:
            if entry not in seen:
                seen.add(entry)
                unique_entries.append(entry)
        save_suffix = st.radio(
            t("review_save_suffix"),
            ["BOL", "BOL COA"],
            horizontal=True,
            key=f"save_suffix_{source_file}",
        )
        renamed = _renamed_pdf_filename(unique_entries, save_suffix)
        st.caption(t("review_save_filename", name=renamed))
        st.session_state.save_folder = st.text_input(
            t("review_save_folder"),
            value=st.session_state.save_folder,
            help=t("review_save_folder_help"),
            key=f"save_folder_input_{source_file}",
        )
        st.download_button(
            t("review_save_download"),
            data=pdf_bytes,
            file_name=renamed,
            mime="application/pdf",
            use_container_width=True,
            key=f"download_renamed_{source_file}_{renamed}",
            disabled=not validated,
        )
        if st.button(
            t("review_save_to_folder"),
            use_container_width=True,
            disabled=not validated or not str(st.session_state.save_folder).strip(),
            key=f"save_folder_btn_{source_file}",
        ):
            try:
                folder = Path(str(st.session_state.save_folder).strip()).expanduser()
                folder.mkdir(parents=True, exist_ok=True)
                target = folder / renamed
                target.write_bytes(pdf_bytes)
                st.success(t("review_save_folder_ok", path=str(target)))
            except Exception as exc:  # noqa: BLE001
                st.error(t("review_save_folder_error", error=exc))

        nav1, nav2 = st.columns(2)
        with nav1:
            if st.button(
                t("review_prev_file"),
                use_container_width=True,
                disabled=index <= 0,
                key="review_prev_file_btn",
            ):
                st.session_state.review_index = index - 1
                st.session_state.review_page = 0
                st.rerun()
        with nav2:
            next_ok = validated and index < len(queue) - 1
            if st.button(
                t("review_next_file"),
                use_container_width=True,
                disabled=not next_ok,
                key="review_next_file_btn",
            ):
                st.session_state.review_index = index + 1
                st.session_state.review_page = 0
                st.rerun()
            elif not validated and index < len(queue) - 1:
                st.caption(t("review_next_blocked"))


def render_missing_bols_report_section() -> None:
    tracking_log = st.session_state.tracking_log
    if tracking_log is None or tracking_log.missing_report.empty:
        with st.expander(t("missing_report_title"), expanded=False):
            st.caption(t("missing_report_empty"))
        return

    report = tracking_log.missing_report
    with st.expander(t("missing_report_title"), expanded=False):
        st.write(
            t(
                "missing_report_count",
                count=len(report),
                total=len(tracking_log.reference),
            )
        )
        st.dataframe(_preview_safe(report), use_container_width=True)

        xlsx_bytes = missing_report_to_excel_bytes(report)
        c1, c2 = st.columns(2)
        with c1:
            st.download_button(
                t("missing_report_download_excel"),
                data=xlsx_bytes,
                file_name="MISSING.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True,
                key="missing_report_download_btn",
            )
        with c2:
            if st.button(
                t("missing_report_copy"),
                use_container_width=True,
                key="missing_report_copy_btn",
            ):
                tsv = missing_report_to_tsv(report)
                try:
                    import pyperclip

                    pyperclip.copy(tsv)
                    st.session_state.missing_report_tsv_fallback = False
                    st.session_state.missing_report_clipboard_tsv = ""
                    st.success(t("copied"))
                except Exception as exc:  # noqa: BLE001
                    st.session_state.missing_report_tsv_fallback = True
                    st.session_state.missing_report_clipboard_tsv = tsv
                    st.warning(t("copy_error", error=exc))

        if (
            st.session_state.missing_report_tsv_fallback
            and st.session_state.missing_report_clipboard_tsv
        ):
            st.text_area(
                t("tsv_manual"),
                value=st.session_state.missing_report_clipboard_tsv,
                height=160,
                key="missing_report_tsv_area",
            )


def render_results_section() -> None:
    st.subheader(t("results_title"))
    if st.session_state.review_queue and not st.session_state.review_complete:
        st.caption(t("results_waiting_review"))
        return

    results: pd.DataFrame = st.session_state.results
    if results is None or results.empty:
        st.caption(t("no_results"))
        return
    for column in RESULT_COLUMNS:
        if column not in results.columns:
            if column in (
                "_BOL Choice Required",
                "_Quantity Choice Required",
                "_Shipper Choice Required",
            ):
                results[column] = False
            elif column == "_Upload Order":
                results[column] = 0
            else:
                results[column] = ""
    st.session_state.results = results

    order_mode = st.radio(
        t("order_mode_label"),
        ORDER_MODES,
        format_func=lambda mode: t(f"order_mode_{mode}"),
        horizontal=True,
        key="results_order_mode",
    )
    ordered_index = order_index(results, order_mode)

    filter_col, validation_col = st.columns(2)
    with filter_col:
        selected_tags = st.multiselect(
            t("tracking_filter_label"),
            STATUS_TAGS,
            default=STATUS_TAGS,
            format_func=lambda tag: t(f"tag_{tag.casefold().replace(' ', '_')}"),
            key="results_tag_filter",
        )
    with validation_col:
        selected_validation = st.multiselect(
            t("validation_filter_label"),
            VALIDATION_TAGS,
            default=VALIDATION_TAGS,
            format_func=lambda tag: t(f"validation_{tag}"),
            key="results_validation_filter",
        )

    status_series = results["Tracking Status"].astype(str)
    tag_mask = status_series.isin(selected_tags) | ~status_series.isin(STATUS_TAGS)

    match_status_series = results["Match Status"].astype(str).str.strip().str.casefold()
    validation_tag_series = match_status_series.map(
        lambda value: "needs" if value in ("unmatched", "partial") else "ok"
    )
    validation_mask = validation_tag_series.isin(selected_validation)

    visible_mask = tag_mask & validation_mask
    view_index = [i for i in ordered_index if visible_mask.loc[i]]
    view = results.loc[view_index]

    allow_dynamic = len(view_index) == len(results)
    editor_source = _status_badge_column(view)
    edited_view = st.data_editor(
        editor_source,
        use_container_width=True,
        num_rows="dynamic" if allow_dynamic else "fixed",
        column_config={
            **{column: None for column in INTERNAL_COLUMNS},
            "●": st.column_config.TextColumn("●", disabled=True),
        },
        key=(
            f"results_editor_{st.session_state.results_version}_"
            f"{order_mode}_{'-'.join(selected_tags)}_{'-'.join(selected_validation)}"
        ),
    )
    # Drop badge column before writing back.
    if "●" in edited_view.columns:
        edited_view = edited_view.drop(columns=["●"])
    if allow_dynamic:
        edited = edited_view
    else:
        edited = results.copy()
        edited.update(edited_view)
    st.session_state.results = edited

    display_rank = {label: position + 1 for position, label in enumerate(edited.index)}

    tracking_status = edited["Tracking Status"].astype(str).str.strip()
    non_duplicate_mask = tracking_status != STATUS_DUPLICATE
    quantity_alerts = edited["Quantity Alert"].astype(str).str.strip()
    alert_count = int(((quantity_alerts != "") & non_duplicate_mask).sum())
    if alert_count:
        st.warning(t("qty_alert", count=alert_count))

    still_missing_count = int((tracking_status == STATUS_STILL_MISSING).sum())
    duplicate_count = int((tracking_status == STATUS_DUPLICATE).sum())
    new_count = int((tracking_status == STATUS_NEW).sum())
    if still_missing_count:
        st.warning(t("still_missing_alert", count=still_missing_count))
    if duplicate_count:
        st.warning(t("duplicate_alert", count=duplicate_count))
    if new_count:
        st.info(t("new_alert", count=new_count))

    needs_validation_count = int(
        (
            edited["Match Status"]
            .astype(str)
            .str.strip()
            .str.casefold()
            .isin(["unmatched", "partial"])
            & non_duplicate_mask
        )
        .sum()
    )
    if needs_validation_count:
        st.warning(t("validation_alert", count=needs_validation_count))

    bol_choice_indices = [
        index
        for index, value in edited["_BOL Choice Required"].items()
        if bool(value) and edited.at[index, "Tracking Status"] != STATUS_DUPLICATE
    ]
    if bol_choice_indices:
        with st.expander(t("bol_choice_title"), expanded=True):
            st.caption(t("bol_choice_help"))
            bol_row = st.selectbox(
                t("bol_result"),
                bol_choice_indices,
                format_func=lambda i: t(
                    "row",
                    row=display_rank.get(i, i),
                    car_id=edited.at[i, "Railcar ID"],
                    number=edited.at[i, "Railcar Number"],
                    supplier=edited.at[i, "Railcar Supplier"],
                    commodity=edited.at[i, "Commodity"],
                ),
                key="bol_choice_row",
            )
            try:
                bol_options = json.loads(str(edited.at[bol_row, "_BOL Options"]))
            except (json.JSONDecodeError, TypeError):
                bol_options = []
            if bol_options:
                supplier_name = str(edited.at[bol_row, "Railcar Supplier"]).strip()
                with st.form("supplier_bol_choice"):
                    option_index = st.selectbox(
                        "Supplier's PO/BOL",
                        range(len(bol_options)),
                        format_func=lambda i: (
                            f"{bol_options[i]['label']}: {bol_options[i]['value']}"
                        ),
                    )
                    remember = st.checkbox(
                        t("remember_supplier", supplier=supplier_name), value=True
                    )
                    apply_choice = st.form_submit_button(
                        t("apply_bol"), type="primary"
                    )
                if apply_choice:
                    chosen = bol_options[option_index]
                    edited.at[bol_row, "Supplier's BOL"] = chosen["value"]
                    edited.at[bol_row, "_BOL Choice Required"] = False
                    if remember:
                        st.session_state.bol_preferences[
                            supplier_name.casefold()
                        ] = chosen["label"]
                        for index in bol_choice_indices:
                            if (
                                str(edited.at[index, "Railcar Supplier"]).strip().casefold()
                                != supplier_name.casefold()
                            ):
                                continue
                            try:
                                row_options = json.loads(
                                    str(edited.at[index, "_BOL Options"])
                                )
                            except (json.JSONDecodeError, TypeError):
                                continue
                            row_choice = next(
                                (
                                    option
                                    for option in row_options
                                    if option["label"].casefold()
                                    == chosen["label"].casefold()
                                ),
                                None,
                            )
                            if row_choice:
                                edited.at[index, "Supplier's BOL"] = row_choice["value"]
                                edited.at[index, "_BOL Choice Required"] = False
                    st.session_state.results = edited
                    st.success(t("bol_applied"))

    unmatched_indices = [
        index
        for index, value in edited["Match Status"].items()
        if (
            str(value).strip().casefold() in ("unmatched", "partial")
            and edited.at[index, "Tracking Status"] != STATUS_DUPLICATE
        )
    ]
    if unmatched_indices:
        with st.expander(t("match_title"), expanded=True):
            selected = st.selectbox(
                t("unmatched"),
                unmatched_indices,
                format_func=lambda i: t(
                    "row", row=display_rank.get(i, i), car_id=edited.at[i, "Railcar ID"],
                    number=edited.at[i, "Railcar Number"],
                    supplier=edited.at[i, "Railcar Supplier"],
                    commodity=edited.at[i, "Commodity"],
                ),
            )
            with st.form("manual_catalog_match"):
                supplier = st.text_input(
                    "Supplier", value=str(edited.at[selected, "Railcar Supplier"])
                )
                commodity = st.text_input(
                    "Commodity", value=str(edited.at[selected, "Commodity"])
                )
                shipper = st.text_input(
                    t("shipper_optional"),
                    value=str(edited.at[selected, "Shipper"])
                    if "Shipper" in edited.columns
                    else "",
                )
                submitted = st.form_submit_button(
                    t("save_match"), type="primary"
                )
            if submitted:
                try:
                    updated_catalog = add_catalog_record(
                        st.session_state.catalog, supplier, commodity, shipper
                    )
                    save_catalog(updated_catalog)
                    st.session_state.catalog = updated_catalog
                    edited.at[selected, "Railcar Supplier"] = supplier.strip()
                    edited.at[selected, "Commodity"] = commodity.strip()
                    if "Shipper" in edited.columns:
                        edited.at[selected, "Shipper"] = shipper.strip()
                    edited.at[selected, "Match Status"] = "matched"
                    if "_Shipper Choice Required" in edited.columns:
                        edited.at[selected, "_Shipper Choice Required"] = False
                    edited.at[selected, "Notes"] = "Match ingresado manualmente."
                    st.session_state.results = edited
                    st.success(t("match_saved"))
                except ValueError as exc:
                    st.error(str(exc))

    export_df = edited.drop(columns=INTERNAL_COLUMNS, errors="ignore")
    csv_bytes = export_df.to_csv(index=False).encode("utf-8-sig")
    xlsx_bytes = dataframe_to_excel_bytes(edited)
    tsv = dataframe_to_tsv(edited)

    c1, c2, c3 = st.columns(3)
    with c1:
        st.download_button(
            t("download_csv"),
            data=csv_bytes,
            file_name="bol_results.csv",
            mime="text/csv",
            use_container_width=True,
        )
    with c2:
        st.download_button(
            t("download_excel"),
            data=xlsx_bytes,
            file_name="bol_results.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )
    with c3:
        if st.button(t("copy"), use_container_width=True):
            try:
                import pyperclip

                pyperclip.copy(tsv)
                st.session_state.show_tsv_fallback = False
                st.session_state.clipboard_tsv = ""
                st.success(t("copied"))
            except Exception as exc:  # noqa: BLE001
                st.session_state.show_tsv_fallback = True
                st.session_state.clipboard_tsv = tsv
                st.warning(t("copy_error", error=exc))

    if st.session_state.show_tsv_fallback and st.session_state.clipboard_tsv:
        st.text_area(
            t("tsv_manual"),
            value=st.session_state.clipboard_tsv,
            height=160,
        )


def main() -> None:
    init_state()
    st.title("BOL PDF Analyzer")
    render_sidebar()
    st.write(t("intro"))
    render_catalog_section()
    st.divider()
    render_analysis_section()
    st.divider()
    render_review_section()
    st.divider()
    render_missing_bols_report_section()
    st.divider()
    render_results_section()


if __name__ == "__main__":
    main()
