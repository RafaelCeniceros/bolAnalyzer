"""Local Streamlit app for BOL PDF analysis."""

from __future__ import annotations

import json
import io
import re
import sys
import zipfile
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
    blank_result_row,
    clear_invalid_railcar_note,
    dataframe_to_excel_bytes,
    dataframe_to_tsv,
    file_dependencies,
    normalize_quantity_value,
    normalize_railcar_fields,
    normalize_seal_numbers,
    railcar_fields_valid,
    row_dependencies_resolved,
)
from src.catalog import (
    add_catalog_record,
    catalog_from_tracking_reference,
    catalog_to_excel_bytes,
    load_cached_catalog,
    save_catalog,
    suppliers_in_catalog,
    commodities_for_supplier,
    shippers_for_supplier_commodity,
)
from src.coa_matching import (
    AMBIGUOUS,
    MATCHED,
    eligible_targets,
    match_coa,
    unique_zip_names,
)
from src.llm_client import DEFAULT_MODELS, LLMClient
from src.llm_config import clear_llm_config, load_llm_config, save_llm_config
from src.missing_bols import (
    ORDER_MODES,
    STATUS_DUPLICATE,
    STATUS_INVALID,
    STATUS_NEW,
    STATUS_SOLVED,
    STATUS_STILL_MISSING,
    STATUS_TAGS,
    EntryCounter,
    augment_with_still_missing,
    classify_results,
    load_tracking_log,
    load_tracking_log_from_paste,
    missing_report_to_excel_bytes,
    missing_report_to_tsv,
    order_index,
    reclassify_session,
)
from src.pdf_extract import extract_pdf_text
from src.pdf_preview import pdf_page_count, preview_available, render_pdf_page

st.set_page_config(page_title="BOL PDF Analyzer", page_icon="📄", layout="wide")

VALIDATION_TAGS = ["needs", "ok"]

STATUS_BADGE = {
    STATUS_SOLVED: "🟢 Solved",
    STATUS_NEW: "🟡 New",
    STATUS_DUPLICATE: "🔴 Duplicate",
    STATUS_INVALID: "⚫ Invalid",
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
        "token_help": "Local: se puede guardar en macOS Keychain. Streamlit Cloud: usa Secrets ([llm] api_key).",
        "token_ok": "Token configurado.",
        "token_missing": "Ingresa un API token para analizar PDFs.",
        "llm_save": "Guardar / actualizar configuración",
        "llm_clear": "Borrar configuración guardada",
        "llm_saved": "Configuración guardada; la API key está en macOS Keychain.",
        "llm_cleared": "Configuración LLM guardada eliminada.",
        "llm_save_error": "No se pudo guardar la configuración: {error}",
        "llm_secrets_hint": "En Streamlit Cloud el keychain no está disponible. Configura Secrets con [llm] api_key (y opcionalmente provider/model).",
        "cache_note": "La caché del catálogo solo cambia cuando lo confirmas en el paso 1.",
        "step_1": "1. Tracking Log",
        "step_2": "2. BOLs",
        "step_3": "3. Revisión",
        "step_4": "4. Resultados",
        "setup_title": "1. Tracking Log y catálogo",
        "setup_help": "Carga el Tracking Log obligatorio. La app generará el catálogo activo con combinaciones únicas Supplier + Commodity, excluyendo commodities con `?`.",
        "tracking_required": "Carga el Tracking Log para habilitar los siguientes pasos.",
        "tracking_ready": "Tracking Log y catálogo activo preparados.",
        "setup_summary": "**{total}** filas válidas · **{missing_count}** Missing BOLs · próximo Entry # **{next_entry}** · **{catalog_count}** combinaciones de catálogo",
        "catalog_replace_cache": "Reemplazar catálogo en caché",
        "catalog_cache_replaced": "Catálogo en caché reemplazado con {count} combinaciones.",
        "catalog_empty_tracking": "El Tracking Log no produjo combinaciones Supplier + Commodity válidas sin `?`.",
        "continue_bols": "Continuar a cargar BOLs",
        "kpi_total_rows": "Total filas válidas",
        "kpi_missing": "Missing BOLs detectados",
        "kpi_next_entry": "Próximo Entry #",
        "kpi_catalog": "Combinaciones de catálogo",
        "catalog_ready_banner": "Catálogo preparado.",
        "upload_summary_title": "Resumen de carga",
        "upload_summary_count": "Archivos subidos",
        "upload_summary_size": "Tamaño total",
        "uploaded_files_list": "Archivos cargados",
        "review_work_panel": "Panel de trabajo",
        "review_finalize_card": "Finalización y guardado",
        "catalog_title": "Catálogo Supplier / Commodity / Shipper",
        "catalog_help": "Sube un Excel o CSV con columnas A=Supplier, B=Commodity, C=Shipper. Queda en caché hasta que lo vuelvas a subir.",
        "catalog_upload": "Archivo de catálogo", "catalog_clear": "Limpiar catálogo",
        "catalog_cleared": "Catálogo eliminado.", "catalog_loaded": "Catálogo cargado: {count} filas guardadas en caché.",
        "catalog_error": "No se pudo leer el catálogo: {error}", "catalog_active": "**Catálogo activo:** {count} filas",
        "catalog_preview": "Vista previa del catálogo", "catalog_csv": "Exportar catálogo CSV",
        "catalog_excel": "Exportar catálogo Excel", "catalog_empty": "No hay catálogo en caché. Súbelo antes de analizar PDFs.",
        "analysis_title": "2. Subir y analizar BOLs", "missing_config": "Falta configurar: {items}.",
        "catalog_word": "catálogo", "pdf_upload": "PDF(s) de Bill of Lading",
        "missing_upload": "Tracking Log (Excel)",
        "missing_input_mode": "Cómo cargar el Tracking Log",
        "missing_mode_upload": "Subir archivo",
        "missing_mode_paste": "Pegar desde Excel",
        "missing_paste_help": (
            "Paso 1: copia columnas A–P del Tracking Log (incluye encabezado) y pégalas abajo. "
            "Paso 2: copia solo la columna BK (Activity Report Status, misma cantidad de filas) y pégala. "
            "Luego pulsa Cargar pegado."
        ),
        "missing_paste_ap": "Paso 1: columnas A–P",
        "missing_paste_bk": "Paso 2: columna BK (Activity Report Status)",
        "missing_paste_load": "Cargar pegado",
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
        "review_railcar_id": "Railcar ID",
        "review_railcar_number": "Railcar Number",
        "review_railcar_invalid": "Railcar ID debe ser 4 letras y Railcar Number 1–6 dígitos (ej. GATX 718540).",
        "review_supplier": "Supplier",
        "review_commodity": "Commodity",
        "review_tracking_source": "Datos prioritarios del Missing BOL: **{supplier} / {commodity}**.",
        "review_commodity_clean": "El Commodity del Tracking Log contiene `?`. Elige o escribe el Commodity confirmado sin `?`.",
        "review_bol_number": "BOL number",
        "review_seals": "Seal Numbers",
        "review_search_matches": "Buscar Missing BOLs / duplicados",
        "review_search_done": "Búsqueda actualizada para toda la sesión.",
        "review_false_positive": "No es duplicado (falso positivo)",
        "review_false_positive_done": "Esta coincidencia fue ignorada; se volvió a clasificar la sesión.",
        "review_add_bol": "Agregar otro BOL a este archivo",
        "review_manual_added": "Se agregó un BOL manual pendiente de validación.",
        "review_quantity": "NET quantity",
        "review_manual_value": "Escribir otro valor",
        "review_apply_all": "Aplicar Supplier + Commodity a todos los BOLs de este archivo",
        "review_mark_invalid": "Marcar este New BOL como no válido",
        "review_invalid_info": "Este BOL se incluirá como Invalid en resultados y no consumirá un Entry #.",
        "review_invalid_note": "BOL marcado como no válido.",
        "match_manual_note": "Match ingresado manualmente.",
        "review_confirm_row": "Confirmar este BOL",
        "review_row_confirmed": "BOL confirmado.",
        "review_duplicate_skip": "Confirmar duplicado y omitir documento",
        "review_duplicate_skipped": "Duplicado confirmado; se avanzó al siguiente documento.",
        "review_validated_ok": "Archivo validado. Puedes guardar el PDF y pasar al siguiente.",
        "review_validate_blocked": "Resuelve los pendientes o confirma el duplicado antes de validar.",
        "review_prev_file": "Archivo anterior",
        "review_next_file": "Siguiente archivo",
        "review_continue_file": "Continuar al siguiente archivo",
        "review_finish_files": "Terminar revisión de archivos",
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
        "review_complete": "Revisión completa. Genera los resultados para continuar al paso 4.",
        "review_finalize": "Generar reporte final",
        "missing_report_title": "Reporte de Missing BOLs",
        "missing_report_empty": "Sube el Tracking Log en la sección 2 para generar este reporte.",
        "missing_report_count": "{count} BOLs faltantes (de {total} filas del Tracking Log).",
        "missing_report_preview": "Vista previa del reporte",
        "missing_report_download_excel": "Descargar Excel (MISSING.xlsx)",
        "missing_report_copy": "Copiar al portapapeles",
        "results_title": "4. Resultados finales", "no_results": "Aún no hay resultados. Completa la revisión de archivos.",
        "results_waiting_review": "Termina de validar todos los PDFs en la sección 3 para ver el reporte final.",
        "qty_alert": "{count} BOL(s) no tienen una cantidad NET identificada en LB ni GAL. Revisa las filas marcadas en Quantity Alert.",
        "still_missing_alert": "{count} BOL(s) siguen faltando: aún no se ha encontrado su BOL.",
        "duplicate_alert": "{count} BOL(s) fueron marcados como posible Duplicate. Revísalos en Tracking Status / Notes antes de exportar.",
        "new_alert": "{count} BOL(s) fueron marcados como New con un Entry # asignado automáticamente.",
        "invalid_alert": "{count} BOL(s) fueron marcados como no válidos y no consumieron Entry #.",
        "order_mode_label": "Ordenar por",
        "order_mode_status": "Estado (Missing → Nuevos → Duplicados → No válidos)",
        "order_mode_upload": "Orden de carga",
        "order_mode_entry": "Entry #",
        "tracking_filter_label": "Filtrar por estado de seguimiento",
        "tag_still_missing": "Aún faltantes",
        "tag_solved": "Resueltos",
        "tag_new": "Nuevos",
        "tag_duplicate": "Duplicados",
        "tag_invalid": "No válidos",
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
        "intro": "Completa cada paso: Tracking Log, análisis de BOLs, revisión y resultados.",
        "stepper_toggle": "Pasos del flujo",
        "stepper_progress": "Paso {current} de {total}",
        "header_tracking_ready": "Tracking Log cargado",
        "header_tracking_missing": "Sin Tracking Log",
        "header_catalog": "{count} combinaciones",
        "header_token_missing": "{provider} sin token",
        "sidebar_language": "Idioma",
        "sidebar_saved_config": "Configuración guardada",
        "coa_title": "Renombrar COA / COQ individuales",
        "coa_help": "Sube los COA/COQ que llegaron por separado. Se buscan el Railcar ID y número en el documento y se emparejan con los BOLs Solved o New; los duplicados no se ofrecen.",
        "coa_upload": "PDFs de COA / COQ",
        "coa_no_targets": "No hay BOLs Solved o New con Entry # para asignar COAs.",
        "coa_detected": "Railcar detectado: {railcars}",
        "coa_detected_none": "No se detectó ningún Railcar ID/número en el documento.",
        "coa_status_matched": "Coincidencia automática con Entry # {entry}.",
        "coa_status_ambiguous": "Varias coincidencias posibles; elige el Entry #.",
        "coa_status_unmatched": "Sin coincidencia con BOLs Solved/New; elige el Entry # manualmente u omítelo.",
        "coa_entry": "Entry # destino",
        "coa_skip": "Omitir",
        "coa_target_name": "Nuevo nombre: `{name}`",
        "coa_download": "Descargar",
        "coa_download_zip": "Descargar todos (ZIP)",
        "coa_summary": "{assigned} de {total} archivos asignados.",
        "coa_skipped_warning": "{count} archivo(s) omitidos no se incluirán en el ZIP.",
        "coa_read_error": "No se pudo leer `{name}`: {error}",
    },
    "en": {
        "session": "LLM Session", "provider": "Provider", "model": "Model",
        "default": "Default: {model}", "token": "API token",
        "token_help": "Local: can be stored in macOS Keychain. Streamlit Cloud: use Secrets ([llm] api_key).",
        "token_ok": "Token configured.",
        "token_missing": "Enter an API token to analyze PDFs.",
        "llm_save": "Save / update configuration",
        "llm_clear": "Clear saved configuration",
        "llm_saved": "Configuration saved; the API key is in macOS Keychain.",
        "llm_cleared": "Saved LLM configuration cleared.",
        "llm_save_error": "Could not save configuration: {error}",
        "llm_secrets_hint": "On Streamlit Cloud the OS keychain is unavailable. Set Secrets with [llm] api_key (and optionally provider/model).",
        "cache_note": "The catalog cache changes only when you confirm it in step 1.",
        "step_1": "1. Tracking Log",
        "step_2": "2. BOLs",
        "step_3": "3. Review",
        "step_4": "4. Results",
        "setup_title": "1. Tracking Log and catalog",
        "setup_help": "Load the required Tracking Log. The app will build the active catalog from unique Supplier + Commodity pairs, excluding commodities containing `?`.",
        "tracking_required": "Load the Tracking Log to unlock the next steps.",
        "tracking_ready": "Tracking Log and active catalog are ready.",
        "setup_summary": "**{total}** valid rows · **{missing_count}** Missing BOLs · next Entry # **{next_entry}** · **{catalog_count}** catalog combinations",
        "catalog_replace_cache": "Replace cached catalog",
        "catalog_cache_replaced": "Cached catalog replaced with {count} combinations.",
        "catalog_empty_tracking": "The Tracking Log produced no valid Supplier + Commodity pairs without `?`.",
        "continue_bols": "Continue to BOL upload",
        "kpi_total_rows": "Total valid rows",
        "kpi_missing": "Missing BOLs detected",
        "kpi_next_entry": "Next Entry #",
        "kpi_catalog": "Catalog combinations",
        "catalog_ready_banner": "Catalog ready.",
        "upload_summary_title": "Upload summary",
        "upload_summary_count": "Files uploaded",
        "upload_summary_size": "Total size",
        "uploaded_files_list": "Uploaded files",
        "review_work_panel": "Work panel",
        "review_finalize_card": "Finalize and save",
        "catalog_title": "Supplier / Commodity / Shipper Catalog",
        "catalog_help": "Upload an Excel or CSV with columns A=Supplier, B=Commodity, C=Shipper. It remains cached until replaced.",
        "catalog_upload": "Catalog file", "catalog_clear": "Clear catalog",
        "catalog_cleared": "Catalog cleared.", "catalog_loaded": "Catalog loaded: {count} rows saved in cache.",
        "catalog_error": "Could not read the catalog: {error}", "catalog_active": "**Active catalog:** {count} rows",
        "catalog_preview": "Catalog preview", "catalog_csv": "Export catalog CSV",
        "catalog_excel": "Export catalog Excel", "catalog_empty": "No cached catalog. Upload one before analyzing PDFs.",
        "analysis_title": "2. Upload and analyze BOLs", "missing_config": "Missing configuration: {items}.",
        "catalog_word": "catalog", "pdf_upload": "Bill of Lading PDF(s)",
        "missing_upload": "Tracking Log (Excel)",
        "missing_input_mode": "How to load the Tracking Log",
        "missing_mode_upload": "Upload file",
        "missing_mode_paste": "Paste from Excel",
        "missing_paste_help": (
            "Step 1: copy columns A–P from the Tracking Log (include the header) and paste below. "
            "Step 2: copy only column BK (Activity Report Status, same number of rows) and paste. "
            "Then click Load paste."
        ),
        "missing_paste_ap": "Step 1: columns A–P",
        "missing_paste_bk": "Step 2: column BK (Activity Report Status)",
        "missing_paste_load": "Load paste",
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
        "review_railcar_id": "Railcar ID",
        "review_railcar_number": "Railcar Number",
        "review_railcar_invalid": "Railcar ID must be 4 letters and Railcar Number 1–6 digits (e.g. GATX 718540).",
        "review_supplier": "Supplier",
        "review_commodity": "Commodity",
        "review_tracking_source": "First-party Missing BOL values: **{supplier} / {commodity}**.",
        "review_commodity_clean": "The Tracking Log Commodity contains `?`. Choose or enter the confirmed Commodity without `?`.",
        "review_bol_number": "BOL number",
        "review_seals": "Seal Numbers",
        "review_search_matches": "Search Missing BOLs / duplicates",
        "review_search_done": "Search updated across the session.",
        "review_false_positive": "Not a duplicate (false positive)",
        "review_false_positive_done": "This match was ignored and the session was reclassified.",
        "review_add_bol": "Add another BOL to this file",
        "review_manual_added": "A manual BOL was added and requires validation.",
        "review_quantity": "NET quantity",
        "review_manual_value": "Enter another value",
        "review_apply_all": "Apply Supplier + Commodity to all BOLs in this file",
        "review_mark_invalid": "Mark this New BOL as invalid",
        "review_invalid_info": "This BOL will appear as Invalid in final results and will not consume an Entry #.",
        "review_invalid_note": "BOL marked as invalid.",
        "match_manual_note": "Match entered manually.",
        "review_confirm_row": "Confirm this BOL",
        "review_row_confirmed": "BOL confirmed.",
        "review_duplicate_skip": "Confirm duplicate and skip document",
        "review_duplicate_skipped": "Duplicate confirmed; advanced to the next document.",
        "review_validated_ok": "File validated. You can save the PDF and move to the next file.",
        "review_validate_blocked": "Resolve open dependencies or confirm the duplicate before validating.",
        "review_prev_file": "Previous file",
        "review_next_file": "Next file",
        "review_continue_file": "Continue to next file",
        "review_finish_files": "Finish file review",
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
        "review_complete": "Review complete. Generate results to continue to step 4.",
        "review_finalize": "Generate final report",
        "missing_report_title": "Missing BOLs Report",
        "missing_report_empty": "Upload the Tracking Log in section 2 to generate this report.",
        "missing_report_count": "{count} missing BOLs (out of {total} Tracking Log rows).",
        "missing_report_preview": "Report preview",
        "missing_report_download_excel": "Download Excel (MISSING.xlsx)",
        "missing_report_copy": "Copy to clipboard",
        "results_title": "4. Final results", "no_results": "No results yet. Complete the file review.",
        "results_waiting_review": "Finish validating all PDFs in section 3 to see the final report.",
        "qty_alert": "{count} BOL(s) do not have a NET quantity identified in LB or GAL. Review rows marked in Quantity Alert.",
        "still_missing_alert": "{count} BOL(s) are still missing: no matching BOL has been found yet.",
        "duplicate_alert": "{count} BOL(s) were flagged as possible Duplicate. Review them in Tracking Status / Notes before exporting.",
        "new_alert": "{count} BOL(s) were flagged as New with an automatically assigned Entry #.",
        "invalid_alert": "{count} BOL(s) were marked Invalid and did not consume an Entry #.",
        "order_mode_label": "Order by",
        "order_mode_status": "Status (Missing → New → Duplicates → Invalid)",
        "order_mode_upload": "Upload order",
        "order_mode_entry": "Entry #",
        "tracking_filter_label": "Filter by tracking status",
        "tag_still_missing": "Still Missing",
        "tag_solved": "Solved",
        "tag_new": "New",
        "tag_duplicate": "Duplicates",
        "tag_invalid": "Invalid",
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
        "intro": "Complete each step: Tracking Log, BOL analysis, review, and results.",
        "stepper_toggle": "Workflow steps",
        "stepper_progress": "Step {current} of {total}",
        "header_tracking_ready": "Tracking Log loaded",
        "header_tracking_missing": "No Tracking Log",
        "header_catalog": "{count} combinations",
        "header_token_missing": "{provider} has no token",
        "sidebar_language": "Language",
        "sidebar_saved_config": "Saved configuration",
        "coa_title": "Rename standalone COA / COQ",
        "coa_help": "Upload COA/COQ files that arrived separately. The Railcar ID and number are read from each document and matched to Solved or New BOLs; duplicates are not offered.",
        "coa_upload": "COA / COQ PDFs",
        "coa_no_targets": "There are no Solved or New BOLs with an Entry # to assign COAs to.",
        "coa_detected": "Detected railcar: {railcars}",
        "coa_detected_none": "No Railcar ID/number was detected in the document.",
        "coa_status_matched": "Automatically matched to Entry # {entry}.",
        "coa_status_ambiguous": "Several possible matches; choose the Entry #.",
        "coa_status_unmatched": "No match with Solved/New BOLs; choose the Entry # manually or skip it.",
        "coa_entry": "Target Entry #",
        "coa_skip": "Skip",
        "coa_target_name": "New name: `{name}`",
        "coa_download": "Download",
        "coa_download_zip": "Download all (ZIP)",
        "coa_summary": "{assigned} of {total} files assigned.",
        "coa_skipped_warning": "{count} skipped file(s) will not be included in the ZIP.",
        "coa_read_error": "Could not read `{name}`: {error}",
    },
}


def t(key: str, **values: object) -> str:
    language = st.session_state.get("language", "es")
    return TEXT[language][key].format(**values)


def inject_ui_styles() -> None:
    """Small CSS layer on top of the config.toml theme."""
    st.markdown(
        """
<style>
.block-container {
  padding-top: 2.2rem;
  max-width: 1500px;
}
.bol-header {
  padding: 0.2rem 0 0.4rem;
}
.bol-header-title {
  font-size: 1.85rem;
  font-weight: 750;
  letter-spacing: -0.02em;
  line-height: 1.15;
  background: linear-gradient(90deg, #FF6B5A 0%, #FFB199 100%);
  -webkit-background-clip: text;
  background-clip: text;
  color: transparent;
}
.bol-header-subtitle {
  margin-top: 0.25rem;
  font-size: 0.92rem;
  opacity: 0.72;
}
div[data-testid="stVerticalBlockBorderWrapper"] {
  box-shadow: 0 6px 24px rgba(0, 0, 0, 0.25);
}
div[data-testid="stMetric"] {
  background: linear-gradient(180deg, rgba(255,255,255,0.035), rgba(255,255,255,0.01));
}
div[data-testid="stMetricValue"] {
  font-weight: 700;
}
div[data-testid="stExpander"] details summary p {
  font-weight: 600;
}
div[data-testid="stFileUploader"] section {
  border: 1.5px dashed rgba(255, 107, 90, 0.55);
}
div[data-testid="stImage"] img,
div[data-testid="stImage"] > img {
  background: #ffffff !important;
  border-radius: 4px;
  max-width: 100% !important;
  height: auto !important;
  object-fit: contain !important;
}
div[data-testid="stImage"] {
  background: #1C2230;
  border-radius: 0.6rem;
  padding: 0.35rem;
}
</style>
        """,
        unsafe_allow_html=True,
    )


def render_section_header(icon: str, title: str, caption: str = "") -> None:
    st.subheader(f"{icon} {title}", anchor=False)
    if caption:
        st.caption(caption)


def _format_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def _streamlit_secrets_mapping() -> dict[str, object] | None:
    """Best-effort copy of st.secrets (missing file is fine locally)."""
    try:
        llm = st.secrets.get("llm", None)
    except Exception:  # noqa: BLE001
        return None
    if llm is None:
        return {}
    try:
        return {"llm": dict(llm)}
    except Exception:  # noqa: BLE001
        return {"llm": llm}


def init_state() -> None:
    needs_saved_llm = any(
        key not in st.session_state for key in ("api_key", "provider", "model")
    )
    saved_llm = (
        load_llm_config(secrets=_streamlit_secrets_mapping())
        if needs_saved_llm
        else None
    )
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
    if "tracking_log_signature" not in st.session_state:
        st.session_state.tracking_log_signature = ""
    if "ui_step" not in st.session_state:
        st.session_state.ui_step = 1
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
    if "duplicate_overrides" not in st.session_state:
        st.session_state.duplicate_overrides = set()
    if "review_duplicate_confirmed" not in st.session_state:
        st.session_state.review_duplicate_confirmed = set()


@st.cache_data(show_spinner=False)
def _cached_render_page(pdf_bytes: bytes, page_index: int, zoom: float) -> bytes:
    return render_pdf_page(pdf_bytes, page_index, zoom)


def _show_pdf_page(pdf_bytes: bytes, page_index: int, zoom: float) -> None:
    """Render a PDF page preview; BytesIO avoids blank-image edge cases."""
    png = _cached_render_page(pdf_bytes, page_index, zoom)
    st.image(io.BytesIO(png), width="stretch")


def _match_fingerprint_for_row(
    row: pd.Series, source_file: str, row_idx: object
) -> str:
    reason = str(row.get("Duplicate Reason") or row.get("Notes") or "")
    row_id = str(row.get("_Row ID") or f"{source_file}:{row_idx}")
    return str(
        row.get("_Match Fingerprint")
        or f"legacy|{row_id}|{reason.casefold()}"
    )


def _render_duplicate_controls(
    source_file: str, row: pd.Series, row_idx: object
) -> None:
    """Per-BOL duplicate confirmation and false-positive override."""
    duplicate_confirmed = set(st.session_state.review_duplicate_confirmed)
    reason = str(row.get("Duplicate Reason") or row.get("Notes") or "")
    fingerprint = _match_fingerprint_for_row(row, source_file, row_idx)
    st.error(t("review_dup_alert", reason=reason or "—"))
    confirmed_duplicate = st.checkbox(
        t("review_dup_confirm"),
        value=bool(fingerprint and fingerprint in duplicate_confirmed),
        key=f"dup_confirm_{fingerprint}",
    )
    if fingerprint:
        if confirmed_duplicate:
            duplicate_confirmed.add(fingerprint)
        else:
            duplicate_confirmed.discard(fingerprint)
    st.session_state.review_duplicate_confirmed = duplicate_confirmed
    if st.button(
        t("review_false_positive"),
        key=f"dup_false_positive_{fingerprint}",
    ):
        if fingerprint:
            st.session_state.duplicate_overrides.add(fingerprint)
            duplicate_confirmed.discard(fingerprint)
            st.session_state.review_duplicate_confirmed = duplicate_confirmed
        _reclassify_all_reviews()
        st.session_state.results_version += 1
        st.success(t("review_false_positive_done"))
        st.rerun()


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
    """Build `{Entry#} BOL.pdf`, `{Entry#} COA.pdf` or `{Entry#}, {Entry#} BOL COA.pdf`."""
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
    safe_suffix = suffix if suffix in ("BOL COA", "COA") else "BOL"
    return f"{entry_label} {safe_suffix}.pdf"


def finalize_review_results() -> None:
    _reclassify_all_reviews()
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
    combined = augment_with_still_missing(
        combined,
        st.session_state.tracking_log,
        language=st.session_state.get("language", "es"),
    )
    st.session_state.results = combined
    st.session_state.results_version += 1
    st.session_state.review_complete = True
    st.session_state.ui_step = 4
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


def _reclassify_all_reviews() -> None:
    if st.session_state.tracking_log is None:
        _resequence_new_entries()
        return
    st.session_state.review_results = reclassify_session(
        st.session_state.review_queue,
        st.session_state.review_results,
        st.session_state.tracking_log,
        set(st.session_state.duplicate_overrides),
        language=st.session_state.get("language", "es"),
    )
    new_count = sum(
        int((frame["Tracking Status"].astype(str) == STATUS_NEW).sum())
        for frame in st.session_state.review_results.values()
        if "Tracking Status" in frame.columns
    )
    start = int(st.session_state.tracking_log.max_entry if st.session_state.tracking_log else 0)
    st.session_state.entry_counter = EntryCounter(start + new_count)


def _reset_analysis_state() -> None:
    """Clear analysis/review outputs while preserving LLM and Tracking Log setup."""
    st.session_state.pending_files = []
    st.session_state.pending_file_index = 0
    st.session_state.pipeline_status = "idle"
    st.session_state.entry_counter = None
    st.session_state.next_upload_order = 0
    st.session_state.review_queue = []
    st.session_state.review_results = {}
    st.session_state.review_validated = set()
    st.session_state.review_confirmed_rows = {}
    st.session_state.review_index = 0
    st.session_state.review_page = 0
    st.session_state.review_zoom = 1.5
    st.session_state.review_dup_confirmed = {}
    st.session_state.duplicate_overrides = set()
    st.session_state.review_duplicate_confirmed = set()
    st.session_state.review_complete = False
    st.session_state.results = pd.DataFrame(columns=RESULT_COLUMNS)
    st.session_state.results_version += 1
    st.session_state.show_tsv_fallback = False
    st.session_state.clipboard_tsv = ""


def _tracking_signature(tracking_log) -> str:
    reference = tracking_log.reference
    if reference.empty:
        return "empty"
    columns = [
        column
        for column in ("Entry #", "Railcar ID", "Railcar Number", "Railcar Supplier", "Commodity")
        if column in reference.columns
    ]
    hashes = pd.util.hash_pandas_object(reference[columns].fillna(""), index=True)
    return str(int(hashes.sum()))


def _activate_tracking_log(tracking_log) -> None:
    """Install a Tracking Log and its derived in-memory catalog."""
    signature = _tracking_signature(tracking_log)
    previous = str(st.session_state.tracking_log_signature or "")
    if previous and previous != signature and (
        st.session_state.pending_files or st.session_state.review_queue
    ):
        _reset_analysis_state()
    st.session_state.tracking_log = tracking_log
    st.session_state.tracking_log_signature = signature
    st.session_state.catalog = catalog_from_tracking_reference(tracking_log.reference)


def render_sidebar() -> None:
    with st.sidebar:
        english = st.toggle(
            "Español / English",
            value=st.session_state.language == "en",
            key="language_toggle",
        )
        new_language = "en" if english else "es"
        if new_language != st.session_state.language:
            st.session_state.language = new_language
            if st.session_state.review_queue:
                _reclassify_all_reviews()
                st.session_state.results_version += 1
        else:
            st.session_state.language = new_language
        st.markdown(f"### :material/smart_toy: {t('session')}")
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
            st.badge(t("token_ok"), icon=":material/check_circle:", color="green")
        else:
            st.badge(t("token_missing"), icon=":material/warning:", color="orange")
            st.caption(t("llm_secrets_hint"))

        if st.button(
            t("llm_save"),
            icon=":material/save:",
            type="primary",
            use_container_width=True,
        ):
            try:
                save_llm_config(
                    st.session_state.provider,
                    st.session_state.model,
                    st.session_state.api_key,
                )
                st.toast(t("llm_saved"), icon=":material/check_circle:")
            except Exception as exc:  # noqa: BLE001
                st.error(t("llm_save_error", error=exc))
                st.caption(t("llm_secrets_hint"))
        if st.button(
            t("llm_clear"),
            icon=":material/delete:",
            type="tertiary",
            use_container_width=True,
        ):
            clear_llm_config()
            st.session_state.api_key = ""
            st.session_state.provider = "claude"
            st.session_state.model = DEFAULT_MODELS["claude"]
            st.toast(t("llm_cleared"), icon=":material/delete:")
            st.rerun()

        st.divider()
        st.caption(t("cache_note"))


def render_tracking_setup_section() -> None:
    render_section_header(":material/table_view:", t("setup_title"), t("setup_help"))

    left, right = st.columns([1.35, 1], gap="large")

    with left:
        with st.container(border=True):
            input_mode = st.radio(
                t("missing_input_mode"),
                options=["upload", "paste"],
                format_func=lambda mode: t(
                    "missing_mode_upload" if mode == "upload" else "missing_mode_paste"
                ),
                horizontal=True,
                key="tracking_log_input_mode",
            )

            loaded_now = False
            if input_mode == "upload":
                missing_file = st.file_uploader(
                    t("missing_upload"),
                    type=["xlsx", "xls"],
                    key="tracking_log_uploader",
                    help=t("missing_help"),
                )
                if missing_file is not None:
                    try:
                        missing_file.seek(0)
                        _activate_tracking_log(load_tracking_log(missing_file))
                        loaded_now = True
                    except Exception as exc:  # noqa: BLE001
                        st.error(t("missing_error", error=exc))
            else:
                st.caption(t("missing_paste_help"))
                ap_text = st.text_area(
                    t("missing_paste_ap"),
                    height=160,
                    key="tracking_log_paste_ap",
                )
                bk_text = st.text_area(
                    t("missing_paste_bk"),
                    height=120,
                    key="tracking_log_paste_bk",
                )
                paste_ready = bool(str(ap_text or "").strip()) and bool(
                    str(bk_text or "").strip()
                )
                if st.button(
                    t("missing_paste_load"),
                    disabled=not paste_ready,
                    key="tracking_log_paste_load",
                ):
                    try:
                        _activate_tracking_log(
                            load_tracking_log_from_paste(ap_text, bk_text)
                        )
                        loaded_now = True
                    except Exception as exc:  # noqa: BLE001
                        st.error(t("missing_error", error=exc))

        tracking_log = st.session_state.tracking_log
        catalog = st.session_state.catalog
        if tracking_log is None:
            st.info(t("tracking_required"))
        else:
            if loaded_now:
                st.success(t("tracking_ready"))
            k1, k2, k3, k4 = st.columns(4)
            with k1:
                st.metric(t("kpi_total_rows"), len(tracking_log.reference), border=True)
            with k2:
                st.metric(t("kpi_missing"), len(tracking_log.missing), border=True)
            with k3:
                st.metric(
                    t("kpi_next_entry"), int(tracking_log.max_entry) + 1, border=True
                )
            with k4:
                st.metric(
                    t("kpi_catalog"),
                    len(catalog) if catalog is not None else 0,
                    border=True,
                )
            if catalog is not None and not catalog.empty:
                st.success(t("catalog_ready_banner"))

    with right:
        tracking_log = st.session_state.tracking_log
        catalog = st.session_state.catalog
        with st.container(border=True):
            st.markdown(f"**{t('catalog_preview')}**")
            if catalog is not None and not catalog.empty:
                st.dataframe(
                    catalog, use_container_width=True, height=280, hide_index=True
                )
                if st.button(
                    t("catalog_replace_cache"),
                    type="primary",
                    use_container_width=True,
                    key="catalog_replace_cache_btn",
                ):
                    save_catalog(catalog)
                    st.success(t("catalog_cache_replaced", count=len(catalog)))
                csv_col, xlsx_col = st.columns(2)
                with csv_col:
                    st.download_button(
                        t("catalog_csv"),
                        data=catalog.to_csv(index=False).encode("utf-8-sig"),
                        file_name="bol_catalog.csv",
                        mime="text/csv",
                        use_container_width=True,
                    )
                with xlsx_col:
                    st.download_button(
                        t("catalog_excel"),
                        data=catalog_to_excel_bytes(catalog),
                        file_name="bol_catalog.xlsx",
                        mime=(
                            "application/vnd.openxmlformats-officedocument"
                            ".spreadsheetml.sheet"
                        ),
                        use_container_width=True,
                    )
            elif tracking_log is not None:
                st.error(t("catalog_empty_tracking"))
            else:
                st.caption(t("tracking_required"))

    catalog = st.session_state.catalog
    spacer, action = st.columns([3, 1])
    with action:
        if st.button(
            t("continue_bols"),
            type="primary",
            icon=":material/arrow_forward:",
            disabled=catalog is None or catalog.empty,
            key="continue_to_bols",
            use_container_width=True,
        ):
            st.session_state.ui_step = 2
            st.rerun()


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
                    language=st.session_state.get("language", "es"),
                )
                if frame.empty:
                    st.warning(t("no_bols", name=item["source_file"]))
                    st.session_state.pending_file_index += 1
                    continue

                frame = frame.copy()
                start = int(st.session_state.next_upload_order)
                frame["_Upload Order"] = range(start, start + len(frame))
                frame["_Row ID"] = [
                    f"{item['source_file']}:{upload_order}"
                    for upload_order in range(start, start + len(frame))
                ]
                frame["_Match Fingerprint"] = ""
                st.session_state.next_upload_order = start + len(frame)
                try:
                    page_count = pdf_page_count(pdf_bytes)
                except Exception:  # noqa: BLE001
                    page_count = max(extraction.page_count, 1)
                review_item = {
                    "source_file": item["source_file"],
                    "pdf_bytes": pdf_bytes,
                    "page_count": page_count,
                    "pdf_text": extraction.text,
                }
                st.session_state.review_queue.append(review_item)
                st.session_state.review_results[item["source_file"]] = frame.reset_index(
                    drop=True
                )
                _reclassify_all_reviews()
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


def _resequence_new_entries() -> None:
    """Compact valid New BOL Entry numbers; Invalid rows consume no number."""
    tracking_log = st.session_state.tracking_log
    next_entry = int(tracking_log.max_entry if tracking_log else 0)
    for item in st.session_state.review_queue:
        frame = st.session_state.review_results.get(item["source_file"])
        if frame is None:
            continue
        for row_index in frame.index:
            status = str(frame.at[row_index, "Tracking Status"] or "")
            if status == STATUS_INVALID:
                frame.at[row_index, "Entry #"] = ""
            elif status == STATUS_NEW:
                next_entry += 1
                frame.at[row_index, "Entry #"] = str(next_entry)
        st.session_state.review_results[item["source_file"]] = frame
    st.session_state.entry_counter = EntryCounter(next_entry)


def complete_current_file(source_file: str) -> None:
    """Mark the current file validated but keep it visible for download."""
    _resequence_new_entries()
    st.session_state.review_validated.add(source_file)


def advance_after_validated() -> None:
    """Advance only after the user has had a chance to download the validated PDF."""
    _resequence_new_entries()
    if st.session_state.review_index < len(st.session_state.review_queue) - 1:
        st.session_state.review_index += 1
        st.session_state.review_page = 0
        return
    if st.session_state.pending_file_index < len(st.session_state.pending_files):
        analyze_next_pending_file()
    else:
        st.session_state.pipeline_status = "ready_to_finalize"
        finalize_review_results()


def render_analysis_section() -> None:
    render_section_header(":material/upload_file:", t("analysis_title"))
    catalog = st.session_state.catalog
    tracking_log = st.session_state.tracking_log
    api_ready = bool(st.session_state.api_key)
    catalog_ready = catalog is not None and not catalog.empty
    tracking_ready = tracking_log is not None

    if not api_ready or not catalog_ready or not tracking_ready:
        missing = []
        if not api_ready:
            missing.append("API token")
        if not catalog_ready:
            missing.append(t("catalog_word"))
        if not tracking_ready:
            missing.append("Tracking Log")
        st.warning(t("missing_config", items=", ".join(missing)))

    pdf_files: list = []
    main_col, summary_col = st.columns([3, 1], gap="large")
    with main_col:
        with st.container(border=True):
            uploaded = st.file_uploader(
                t("pdf_upload"),
                type=["pdf"],
                accept_multiple_files=True,
                key="pdf_uploader",
            )
            pdf_files = list(uploaded or [])
            if pdf_files:
                st.caption(t("uploaded_files_list"))
                for pdf in pdf_files:
                    try:
                        size = len(pdf.getvalue())
                    except Exception:  # noqa: BLE001
                        size = 0
                    st.markdown(
                        f":material/picture_as_pdf: **{pdf.name}** "
                        f":gray[· {_format_bytes(size)}]"
                    )

    with summary_col:
        with st.container(border=True):
            st.markdown(f"**{t('upload_summary_title')}**")
            total_size = 0
            for pdf in pdf_files:
                try:
                    total_size += len(pdf.getvalue())
                except Exception:  # noqa: BLE001
                    pass
            st.metric(t("upload_summary_count"), len(pdf_files), border=True)
            st.caption(f"{t('upload_summary_size')}: {_format_bytes(total_size)}")

    spacer, action = st.columns([3, 1])
    with action:
        if st.button(
            t("analyze"),
            type="primary",
            icon=":material/play_arrow:",
            disabled=not (
                api_ready and catalog_ready and tracking_ready and bool(pdf_files)
            ),
            use_container_width=True,
        ):
            pending_files = []
            for pdf in pdf_files:
                pdf.seek(0)
                pending_files.append(
                    {"source_file": pdf.name, "pdf_bytes": pdf.read()}
                )
            _reset_analysis_state()
            st.session_state.pending_files = pending_files
            st.session_state.entry_counter = EntryCounter(
                tracking_log.max_entry
            )
            st.session_state.ui_step = 3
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
    apply_all_available = (
        sum(
            str(row.get("Tracking Status") or "")
            not in (STATUS_DUPLICATE, STATUS_INVALID)
            for _, row in edited.iterrows()
        )
        > 1
    )

    for idx, row in edited.iterrows():
        is_confirmed = int(idx) in confirmed
        status = str(row.get("Tracking Status") or "")
        with st.expander(
            t("review_row", row=int(idx) + 1),
            expanded=not is_confirmed or status == STATUS_DUPLICATE,
        ):
            if status == STATUS_DUPLICATE:
                _render_duplicate_controls(source_file, row, idx)
            if status in (STATUS_NEW, STATUS_INVALID):
                invalid = st.checkbox(
                    t("review_mark_invalid"),
                    value=bool(row.get("_Invalid BOL")) or status == STATUS_INVALID,
                    key=f"guided_invalid_{source_file}_{idx}",
                )
                currently_invalid = status == STATUS_INVALID
                if invalid != currently_invalid:
                    edited.at[idx, "_Invalid BOL"] = invalid
                    edited.at[idx, "Tracking Status"] = (
                        STATUS_INVALID if invalid else STATUS_NEW
                    )
                    notes = str(edited.at[idx, "Notes"] or "")
                    invalid_note = t("review_invalid_note")
                    other_invalid_note = (
                        "BOL marked as invalid."
                        if st.session_state.language == "es"
                        else "BOL marcado como no válido."
                    )
                    if invalid:
                        edited.at[idx, "Entry #"] = ""
                        cleaned = notes.replace(other_invalid_note, "").strip()
                        if invalid_note not in cleaned:
                            cleaned = (cleaned + " " + invalid_note).strip()
                        edited.at[idx, "Notes"] = cleaned
                        confirmed.discard(int(idx))
                    else:
                        edited.at[idx, "Notes"] = (
                            notes.replace(invalid_note, "")
                            .replace(other_invalid_note, "")
                            .strip()
                        )
                    st.session_state.review_confirmed_rows[source_file] = sorted(
                        confirmed
                    )
                    _store_current_review_df(edited)
                    _reclassify_all_reviews()
                    st.session_state.results_version += 1
                    st.rerun()
                if invalid:
                    st.warning(t("review_invalid_info"))
                    continue

            if str(row.get("Tracking Status") or "") == STATUS_SOLVED:
                st.info(
                    t(
                        "review_tracking_source",
                        supplier=str(row.get("Railcar Supplier") or "").strip(),
                        commodity=str(row.get("Commodity") or "").strip(),
                    )
                )
            current_id = str(row.get("Railcar ID") or "").strip()
            current_number = str(row.get("Railcar Number") or "").strip()
            id_values = [current_id] if current_id else []
            number_values = [current_number] if current_number else []
            for _, other in edited.iterrows():
                other_id = str(other.get("Railcar ID") or "").strip()
                other_number = str(other.get("Railcar Number") or "").strip()
                if other_id:
                    id_values.append(other_id)
                if other_number:
                    number_values.append(other_number)
            id_values = list(dict.fromkeys(id_values)) or [""]
            number_values = list(dict.fromkeys(number_values)) or [""]
            col_id, col_num = st.columns(2)
            with col_id:
                railcar_id = st.selectbox(
                    t("review_railcar_id"),
                    id_values,
                    index=0,
                    accept_new_options=True,
                    key=f"guided_railcar_id_{source_file}_{idx}",
                ) or ""
            with col_num:
                railcar_number = st.selectbox(
                    t("review_railcar_number"),
                    number_values,
                    index=0,
                    accept_new_options=True,
                    key=f"guided_railcar_number_{source_file}_{idx}",
                ) or ""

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
            seals = st.text_input(
                t("review_seals"),
                value=str(row.get("Seal Numbers") or "").strip(),
                key=f"guided_seals_{source_file}_{idx}",
                help="73335, 73336, 73337 · 73335-73338",
            )

            if st.button(
                t("review_search_matches"),
                key=f"guided_search_{source_file}_{idx}",
            ):
                car_id, car_num = normalize_railcar_fields(
                    railcar_id, railcar_number
                )
                if not railcar_fields_valid(car_id, car_num):
                    st.error(t("review_railcar_invalid"))
                else:
                    edited.at[idx, "Railcar ID"] = car_id
                    edited.at[idx, "Railcar Number"] = car_num
                    edited.at[idx, "Supplier's BOL"] = str(bol_number).strip()
                    edited.at[idx, "Seal Numbers"] = normalize_seal_numbers(seals)
                    confirmed.discard(int(idx))
                    st.session_state.review_confirmed_rows[source_file] = sorted(
                        confirmed
                    )
                    _store_current_review_df(edited)
                    _reclassify_all_reviews()
                    st.session_state.results_version += 1
                    st.success(t("review_search_done"))
                    st.rerun()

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
            apply_all = False
            if apply_all_available:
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
                car_id, car_num = normalize_railcar_fields(
                    railcar_id, railcar_number
                )
                if not railcar_fields_valid(car_id, car_num):
                    st.error(t("review_railcar_invalid"))
                elif "?" in str(commodity):
                    st.error(t("review_commodity_clean"))
                elif not all(
                    str(value).strip()
                    for value in (supplier, commodity, bol_number, quantity)
                ):
                    st.error(t("review_validate_blocked"))
                else:
                    shipper = str(row.get("Shipper") or "").strip()
                    updated_catalog = add_catalog_record(
                        catalog, supplier, commodity, shipper
                    )
                    st.session_state.catalog = updated_catalog
                    catalog = updated_catalog

                    target_indices = (
                        [
                            other_idx
                            for other_idx, other in edited.iterrows()
                            if str(other.get("Tracking Status") or "")
                            not in (STATUS_DUPLICATE, STATUS_INVALID)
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

                    edited.at[idx, "Railcar ID"] = car_id
                    edited.at[idx, "Railcar Number"] = car_num
                    edited.at[idx, "Notes"] = clear_invalid_railcar_note(
                        edited.at[idx, "Notes"]
                    )
                    edited.at[idx, "Supplier's BOL"] = str(bol_number).strip()
                    edited.at[idx, "Seal Numbers"] = normalize_seal_numbers(seals)
                    edited.at[idx, "Shipped QTY (NET)"] = quantity
                    edited.at[idx, "Quantity Alert"] = ""
                    edited.at[idx, "_BOL Choice Required"] = False
                    edited.at[idx, "_Quantity Choice Required"] = False
                    confirmed.add(int(idx))
                    st.session_state.review_confirmed_rows[source_file] = sorted(
                        confirmed
                    )
                    _store_current_review_df(edited)
                    _reclassify_all_reviews()
                    st.session_state.results_version += 1
                    st.success(t("review_row_confirmed"))
                    st.rerun()
            if is_confirmed:
                st.success(t("review_row_confirmed"))
    return edited


def render_review_section() -> None:
    render_section_header(":material/fact_check:", t("review_title"))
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
    if all_validated and not st.session_state.review_complete:
        finalize_review_results()
        st.rerun()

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
                "_Invalid BOL",
            ):
                frame[column] = False
            elif column == "_Upload Order":
                frame[column] = 0
            else:
                frame[column] = ""

    left, right = st.columns([1, 1], gap="large")

    with left:
        page = int(st.session_state.review_page)
        page = max(0, min(page, page_count - 1))
        st.session_state.review_page = page
        zoom = float(st.session_state.review_zoom)
        if not preview_available():
            st.warning(t("review_preview_unavailable"))
        else:
            try:
                _show_pdf_page(pdf_bytes, page, zoom)
            except Exception as exc:  # noqa: BLE001
                st.error(str(exc))
        st.caption(
            t("review_page", page=page + 1, pages=page_count)
            + f" · {t('review_zoom')}: {zoom:.2f}x"
        )
        ctrl1, ctrl2, ctrl3, ctrl4 = st.columns(4)
        with ctrl1:
            if st.button(
                t("review_prev_page"),
                use_container_width=True,
                disabled=page <= 0,
            ):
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

    with right:
        if validated:
            st.success(t("review_validated_badge"))
        else:
            st.warning(t("review_pending_badge"))

        edited = frame.copy()
        with st.expander(t("review_table"), expanded=True):
            if st.button(
                t("review_add_bol"),
                key=f"review_add_bol_{source_file}",
                use_container_width=True,
            ):
                upload_order = int(st.session_state.next_upload_order)
                manual = blank_result_row(
                    source_file=source_file,
                    upload_order=upload_order,
                    row_id=f"{source_file}:manual:{upload_order}",
                )
                st.session_state.next_upload_order = upload_order + 1
                frame = pd.concat(
                    [frame, pd.DataFrame([manual], columns=RESULT_COLUMNS)],
                    ignore_index=True,
                )
                st.session_state.review_results[source_file] = frame
                st.session_state.review_validated.discard(source_file)
                st.session_state.review_complete = False
                _reclassify_all_reviews()
                st.session_state.results_version += 1
                st.success(t("review_manual_added"))
                st.rerun()

            display_cols = [c for c in REVIEW_EDIT_COLUMNS if c in frame.columns]
            edited_view = st.data_editor(
                _status_badge_column(frame[display_cols]),
                use_container_width=True,
                num_rows="fixed",
                height=220,
                key=f"review_editor_{source_file}_{st.session_state.results_version}",
                disabled=[
                    "●",
                    "Tracking Status",
                    "Duplicate Reason",
                    "Match Status",
                    "Quantity Alert",
                ],
            )
            edited = frame.copy()
            search_fields = {
                "Railcar ID",
                "Railcar Number",
                "Supplier's BOL",
                "Seal Numbers",
            }
            changed_search_rows: set[int] = set()
            for col in display_cols:
                if col in edited_view.columns:
                    if col in search_fields:
                        for row_idx in edited.index:
                            old_value = str(frame.at[row_idx, col] or "").strip()
                            new_value = str(
                                edited_view.at[row_idx, col] or ""
                            ).strip()
                            if old_value != new_value:
                                changed_search_rows.add(int(row_idx))
                    edited[col] = list(edited_view[col])
            if "Seal Numbers" in edited.columns:
                for row_idx in changed_search_rows:
                    edited.at[row_idx, "Seal Numbers"] = normalize_seal_numbers(
                        edited.at[row_idx, "Seal Numbers"]
                    )
            if (
                "_Shipper Choice Required" in edited.columns
                and "Shipper" in edited.columns
            ):
                for idx in edited.index:
                    if bool(edited.at[idx, "_Shipper Choice Required"]) and str(
                        edited.at[idx, "Shipper"]
                    ).strip():
                        edited.at[idx, "_Shipper Choice Required"] = False
            _store_current_review_df(edited)
            if changed_search_rows:
                confirmed_rows = set(
                    st.session_state.review_confirmed_rows.get(source_file, [])
                )
                confirmed_rows.difference_update(changed_search_rows)
                st.session_state.review_confirmed_rows[source_file] = sorted(
                    confirmed_rows
                )
                _reclassify_all_reviews()
                st.session_state.results_version += 1
                st.rerun()

        edited = st.session_state.review_results.get(source_file, edited).copy()

        guide_col, finish_col = st.columns(2, gap="medium")
        with guide_col:
            with st.container(border=True):
                edited = render_guided_validation(source_file, edited)

        with finish_col:
            with st.container(border=True):
                st.markdown(f"**{t('review_finalize_card')}**")
                st.markdown(f"**{t('review_deps')}**")
                all_deps: set[str] = set()
                for _, row in edited.iterrows():
                    all_deps.update(file_dependencies(row))
                actionable = sorted(d for d in all_deps if d != DEP_DUPLICATE)
                if not actionable and DEP_DUPLICATE not in all_deps:
                    st.caption(t("review_dep_none"))
                else:
                    for code in actionable + (
                        [DEP_DUPLICATE] if DEP_DUPLICATE in all_deps else []
                    ):
                        st.write(f"- {_dep_label(code)}")

                for _, row in edited.iterrows():
                    status = str(row.get("Tracking Status") or "")
                    entry = str(row.get("Entry #") or "")
                    if status == STATUS_NEW:
                        st.info(t("review_new_info", entry=entry or "—"))
                    elif status == STATUS_SOLVED:
                        st.success(t("review_solved_info", entry=entry or "—"))
                    elif status == STATUS_INVALID:
                        st.warning(t("review_invalid_info"))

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
                                edited.at[
                                    shipper_row, "_Shipper Choice Required"
                                ] = False
                                _store_current_review_df(edited)
                                st.success(t("shipper_applied"))
                                st.rerun()

                duplicate_confirmed = set(
                    st.session_state.review_duplicate_confirmed
                )
                dup_rows = [
                    idx
                    for idx, row in edited.iterrows()
                    if str(row.get("Tracking Status") or "") == STATUS_DUPLICATE
                ]
                duplicate_fingerprints = {
                    _match_fingerprint_for_row(edited.loc[idx], source_file, idx)
                    for idx in dup_rows
                }
                dup_confirmed = duplicate_fingerprints.issubset(
                    duplicate_confirmed
                )

                non_duplicate_indices = [
                    int(idx)
                    for idx, row in edited.iterrows()
                    if str(row.get("Tracking Status") or "")
                    not in (STATUS_DUPLICATE, STATUS_INVALID)
                ]
                confirmed_rows = set(
                    st.session_state.review_confirmed_rows.get(source_file, [])
                )
                rows_confirmed = all(
                    idx in confirmed_rows for idx in non_duplicate_indices
                )
                deps_ok = all(
                    row_dependencies_resolved(row)
                    for _, row in edited.iterrows()
                    if str(row.get("Tracking Status") or "")
                    not in (STATUS_DUPLICATE, STATUS_INVALID)
                )
                can_validate = (
                    deps_ok and rows_confirmed and dup_confirmed and not validated
                )

                if st.button(
                    t("review_validate"),
                    type="primary",
                    disabled=not can_validate,
                    key=f"validate_{source_file}",
                    use_container_width=True,
                ):
                    _store_current_review_df(edited)
                    complete_current_file(source_file)
                    st.success(t("review_validated_ok"))
                    st.rerun()
                elif not validated and not can_validate:
                    st.caption(t("review_validate_blocked"))
                elif validated:
                    st.success(t("review_validated_ok"))

                st.markdown(f"**{t('review_save_title')}**")
                entry_parts = [
                    str(v).strip()
                    for v in edited["Entry #"].tolist()
                    if str(v).strip()
                ] or ["0"]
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
                    disabled=not validated
                    or not str(st.session_state.save_folder).strip(),
                    key=f"save_folder_btn_{source_file}",
                ):
                    try:
                        folder = Path(
                            str(st.session_state.save_folder).strip()
                        ).expanduser()
                        folder.mkdir(parents=True, exist_ok=True)
                        target = folder / renamed
                        target.write_bytes(pdf_bytes)
                        st.success(t("review_save_folder_ok", path=str(target)))
                    except Exception as exc:  # noqa: BLE001
                        st.error(t("review_save_folder_error", error=exc))

    spacer, nav1, nav2 = st.columns([2, 1, 1])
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
        has_next = (
            index < len(queue) - 1
            or st.session_state.pending_file_index
            < len(st.session_state.pending_files)
        )
        if st.button(
            t("review_continue_file") if has_next else t("review_finish_files"),
            use_container_width=True,
            disabled=not validated,
            key="review_next_file_btn",
            type="primary",
        ):
            advance_after_validated()
            st.rerun()
        elif not validated:
            st.caption(t("review_next_blocked"))



def _coa_document_text(name: str, data: bytes) -> str:
    cache = st.session_state.setdefault("coa_text_cache", {})
    cache_key = f"{name}:{len(data)}"
    if cache_key not in cache:
        cache[cache_key] = extract_pdf_text(io.BytesIO(data)).text
    return cache[cache_key]


def render_coa_rename_section() -> None:
    if not st.session_state.review_complete:
        return
    targets = eligible_targets(st.session_state.results)
    with st.container(border=True):
        st.markdown(f"**{t('coa_title')}**")
        st.caption(t("coa_help"))
        if not targets:
            st.info(t("coa_no_targets"))
            return

        uploaded = list(
            st.file_uploader(
                t("coa_upload"),
                type=["pdf"],
                accept_multiple_files=True,
                key="coa_uploader",
            )
            or []
        )
        if not uploaded:
            return

        skip = -1
        options = [skip] + list(range(len(targets)))
        assigned: list[tuple[str, bytes]] = []
        skipped = 0
        for position, pdf in enumerate(uploaded):
            data = pdf.getvalue()
            file_key = f"{pdf.name}:{len(data)}:{position}"
            st.markdown(f"📄 **{pdf.name}**")
            try:
                text = _coa_document_text(pdf.name, data)
            except Exception as exc:  # noqa: BLE001
                st.error(t("coa_read_error", name=pdf.name, error=exc))
                text = ""

            result = match_coa(text, targets)
            shown_railcars = (
                list(
                    dict.fromkeys(
                        f"{target.railcar_id} {target.railcar_number}"
                        for target in result.targets
                    )
                )
                if result.targets
                else [f"{i} {n}" for i, n in result.railcars]
            )
            if shown_railcars:
                st.caption(t("coa_detected", railcars=", ".join(shown_railcars)))
            else:
                st.caption(t("coa_detected_none"))

            default_index = 0
            if result.status == MATCHED:
                default_index = options.index(targets.index(result.targets[0]))
                st.success(t("coa_status_matched", entry=result.targets[0].entry))
            elif result.status == AMBIGUOUS:
                default_index = options.index(targets.index(result.targets[0]))
                st.warning(t("coa_status_ambiguous"))
            else:
                st.warning(t("coa_status_unmatched"))

            choice = st.selectbox(
                t("coa_entry"),
                options,
                index=default_index,
                format_func=lambda i: t("coa_skip") if i == skip else targets[i].label,
                key=f"coa_entry_{file_key}",
            )
            if choice == skip:
                skipped += 1
                continue
            renamed = _renamed_pdf_filename([targets[choice].entry], "COA")
            st.caption(t("coa_target_name", name=renamed))
            st.download_button(
                t("coa_download"),
                data=data,
                file_name=renamed,
                mime="application/pdf",
                key=f"coa_download_{file_key}_{renamed}",
            )
            assigned.append((renamed, data))

        st.divider()
        st.caption(t("coa_summary", assigned=len(assigned), total=len(uploaded)))
        if skipped:
            st.warning(t("coa_skipped_warning", count=skipped))
        if assigned:
            buffer = io.BytesIO()
            names = unique_zip_names([name for name, _ in assigned])
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                for name, (_, data) in zip(names, assigned):
                    archive.writestr(name, data)
            st.download_button(
                t("coa_download_zip"),
                data=buffer.getvalue(),
                file_name="COAs.zip",
                mime="application/zip",
                type="primary",
                use_container_width=True,
                key="coa_download_zip",
            )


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
        st.dataframe(_preview_safe(report), use_container_width=True, hide_index=True)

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
    render_section_header(":material/insights:", t("results_title"))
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
                "_Invalid BOL",
            ):
                results[column] = False
            elif column == "_Upload Order":
                results[column] = 0
            else:
                results[column] = ""
    st.session_state.results = results

    status_counts = results["Tracking Status"].astype(str).str.strip().value_counts()
    kpi_columns = st.columns(len(STATUS_TAGS))
    for column, tag in zip(kpi_columns, STATUS_TAGS):
        light = STATUS_BADGE.get(tag, tag).split(" ", 1)[0]
        label = t("tag_" + tag.casefold().replace(" ", "_"))
        with column:
            st.metric(
                f"{light} {label}", int(status_counts.get(tag, 0)), border=True
            )

    with st.container(border=True):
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
                format_func=lambda tag: t(
                    f"tag_{tag.casefold().replace(' ', '_')}"
                ),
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
    with st.container(border=True):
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
    actionable_mask = ~tracking_status.isin([STATUS_DUPLICATE, STATUS_INVALID])
    quantity_alerts = edited["Quantity Alert"].astype(str).str.strip()
    alert_count = int(((quantity_alerts != "") & actionable_mask).sum())
    still_missing_count = int((tracking_status == STATUS_STILL_MISSING).sum())
    duplicate_count = int((tracking_status == STATUS_DUPLICATE).sum())
    new_count = int((tracking_status == STATUS_NEW).sum())
    invalid_count = int((tracking_status == STATUS_INVALID).sum())
    needs_validation_count = int(
        (
            edited["Match Status"]
            .astype(str)
            .str.strip()
            .str.casefold()
            .isin(["unmatched", "partial"])
            & actionable_mask
        )
        .sum()
    )

    alert_messages: list[tuple[str, str]] = []
    if alert_count:
        alert_messages.append(("warning", t("qty_alert", count=alert_count)))
    if still_missing_count:
        alert_messages.append(
            ("warning", t("still_missing_alert", count=still_missing_count))
        )
    if duplicate_count:
        alert_messages.append(
            ("warning", t("duplicate_alert", count=duplicate_count))
        )
    if new_count:
        alert_messages.append(("info", t("new_alert", count=new_count)))
    if invalid_count:
        alert_messages.append(("info", t("invalid_alert", count=invalid_count)))
    if needs_validation_count:
        alert_messages.append(
            ("warning", t("validation_alert", count=needs_validation_count))
        )
    if alert_messages:
        with st.container(border=True):
            for level, message in alert_messages:
                if level == "warning":
                    st.warning(message)
                else:
                    st.info(message)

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
                    st.session_state.catalog = updated_catalog
                    edited.at[selected, "Railcar Supplier"] = supplier.strip()
                    edited.at[selected, "Commodity"] = commodity.strip()
                    if "Shipper" in edited.columns:
                        edited.at[selected, "Shipper"] = shipper.strip()
                    edited.at[selected, "Match Status"] = "matched"
                    if "_Shipper Choice Required" in edited.columns:
                        edited.at[selected, "_Shipper Choice Required"] = False
                    edited.at[selected, "Notes"] = t("match_manual_note")
                    st.session_state.results = edited
                    st.success(t("match_saved"))
                except ValueError as exc:
                    st.error(str(exc))

    export_df = edited.drop(columns=INTERNAL_COLUMNS, errors="ignore")
    csv_bytes = export_df.to_csv(index=False).encode("utf-8-sig")
    xlsx_bytes = dataframe_to_excel_bytes(edited)
    tsv = dataframe_to_tsv(edited)

    with st.container(border=True):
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


def _max_unlocked_step() -> int:
    if st.session_state.review_complete:
        return 4
    if st.session_state.review_queue or st.session_state.pending_files:
        return 3
    catalog = st.session_state.catalog
    if (
        st.session_state.tracking_log is not None
        and catalog is not None
        and not catalog.empty
    ):
        return 2
    return 1


def render_stepper() -> int:
    max_step = _max_unlocked_step()
    current = int(st.session_state.ui_step)
    if current > max_step:
        current = max_step
    if (
        current == 1
        and st.session_state.tracking_log is None
        and st.session_state.review_queue
    ):
        current = 3
    st.session_state.ui_step = current

    with st.expander(t("stepper_toggle"), expanded=True):
        st.progress(
            (current - 1) / 3,
            text=t("stepper_progress", current=current, total=4),
        )
        columns = st.columns(4, gap="small")
        for step, column in enumerate(columns, start=1):
            if step > max_step:
                icon = ":material/lock:"
            elif step < current:
                icon = ":material/check_circle:"
            else:
                icon = None
            with column:
                if st.button(
                    t(f"step_{step}"),
                    key=f"wizard_step_{step}",
                    type="primary" if step == current else "secondary",
                    disabled=step > max_step,
                    icon=icon,
                    use_container_width=True,
                ):
                    st.session_state.ui_step = step
                    st.rerun()
    return current


def render_header() -> None:
    title_col, status_col = st.columns([3, 2], vertical_alignment="center")
    with title_col:
        st.markdown(
            '<div class="bol-header">'
            '<div class="bol-header-title">BOL PDF Analyzer</div>'
            f'<div class="bol-header-subtitle">{t("intro")}</div>'
            "</div>",
            unsafe_allow_html=True,
        )
    with status_col:
        tracking_log = st.session_state.tracking_log
        catalog = st.session_state.catalog
        catalog_count = 0 if catalog is None else len(catalog)
        with st.container(horizontal=True, horizontal_alignment="right", gap="small"):
            if tracking_log is not None:
                st.badge(
                    t("header_tracking_ready"),
                    icon=":material/task_alt:",
                    color="green",
                )
            else:
                st.badge(
                    t("header_tracking_missing"),
                    icon=":material/upload_file:",
                    color="gray",
                )
            st.badge(
                t("header_catalog", count=catalog_count),
                icon=":material/category:",
                color="blue" if catalog_count else "gray",
            )
            provider = "Claude" if st.session_state.provider == "claude" else "GPT"
            if st.session_state.api_key:
                st.badge(provider, icon=":material/key:", color="green")
            else:
                st.badge(
                    t("header_token_missing", provider=provider),
                    icon=":material/key_off:",
                    color="orange",
                )


def main() -> None:
    init_state()
    inject_ui_styles()
    render_sidebar()
    render_header()
    step = render_stepper()
    if step == 1:
        render_tracking_setup_section()
    elif step == 2:
        render_analysis_section()
    elif step == 3:
        render_review_section()
    else:
        render_results_section()
        render_coa_rename_section()
        st.divider()
        render_missing_bols_report_section()


if __name__ == "__main__":
    main()
