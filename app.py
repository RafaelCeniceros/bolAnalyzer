"""Local Streamlit app for BOL PDF analysis."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.bol_analyzer import (
    INTERNAL_COLUMNS,
    RESULT_COLUMNS,
    analyze_pdf_text,
    dataframe_to_excel_bytes,
    dataframe_to_tsv,
)
from src.catalog import (
    add_catalog_record,
    catalog_to_excel_bytes,
    clear_cached_catalog,
    load_cached_catalog,
    load_catalog,
    save_catalog,
)
from src.llm_client import DEFAULT_MODELS, LLMClient
from src.missing_bols import apply_entry_matches, load_missing_bols
from src.pdf_extract import extract_pdf_text

st.set_page_config(page_title="BOL PDF Analyzer", page_icon="📄", layout="wide")

TEXT = {
    "es": {
        "session": "Sesión LLM", "provider": "Proveedor", "model": "Modelo",
        "default": "Por defecto: {model}", "token": "API token",
        "token_help": "Se guarda solo en esta sesión (no en disco).",
        "token_ok": "Token configurado para esta sesión.",
        "token_missing": "Ingresa un API token para analizar PDFs.",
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
        "missing_upload": "Missing BOLs (Excel, opcional)",
        "missing_help": "Si Railcar ID y Railcar # coinciden, agrega el Entry # al resultado.",
        "missing_loaded": "Missing BOLs cargado: {count} railcars disponibles para cruce.",
        "missing_error": "No se pudo leer Missing BOLs: {error}", "analyze": "Analizar PDFs",
        "processing": "Procesando `{name}` ({current}/{total})…",
        "scanned": "`{name}` parece escaneado o sin texto extraíble ({chars} chars / {pages} páginas). La extracción puede fallar o ser incompleta en esta versión.",
        "no_text": "Sin texto en `{name}`. Se omite.", "no_bols": "No se detectaron BOL en `{name}`.",
        "bol_count": "`{name}`: {count} BOL(s).", "pdf_error": "Error en `{name}`: {error}",
        "results_title": "3. Resultados", "no_results": "Aún no hay resultados.",
        "qty_alert": "{count} BOL(s) no tienen una cantidad NET identificada en LB ni GAL. Revisa las filas marcadas en Quantity Alert.",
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
        "token_help": "Stored only for this session (never written to disk).",
        "token_ok": "Token configured for this session.",
        "token_missing": "Enter an API token to analyze PDFs.",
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
        "missing_upload": "Missing BOLs (optional Excel)",
        "missing_help": "When Railcar ID and Railcar # match, adds the Entry # to the result.",
        "missing_loaded": "Missing BOLs loaded: {count} railcars available for matching.",
        "missing_error": "Could not read Missing BOLs: {error}", "analyze": "Analyze PDFs",
        "processing": "Processing `{name}` ({current}/{total})…",
        "scanned": "`{name}` appears scanned or has no extractable text ({chars} chars / {pages} pages). Extraction may fail or be incomplete.",
        "no_text": "No text found in `{name}`. Skipped.", "no_bols": "No BOLs detected in `{name}`.",
        "bol_count": "`{name}`: {count} BOL(s).", "pdf_error": "Error in `{name}`: {error}",
        "results_title": "3. Results", "no_results": "No results yet.",
        "qty_alert": "{count} BOL(s) do not have a NET quantity identified in LB or GAL. Review rows marked in Quantity Alert.",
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
    if "language" not in st.session_state:
        st.session_state.language = "es"
    if "api_key" not in st.session_state:
        st.session_state.api_key = ""
    if "provider" not in st.session_state:
        st.session_state.provider = "claude"
    if "model" not in st.session_state:
        st.session_state.model = DEFAULT_MODELS["claude"]
    if "catalog" not in st.session_state:
        cached = load_cached_catalog()
        st.session_state.catalog = cached
    if "results" not in st.session_state:
        st.session_state.results = pd.DataFrame(columns=RESULT_COLUMNS)
    if "clipboard_tsv" not in st.session_state:
        st.session_state.clipboard_tsv = ""
    if "show_tsv_fallback" not in st.session_state:
        st.session_state.show_tsv_fallback = False
    if "missing_bols" not in st.session_state:
        st.session_state.missing_bols = None
    if "bol_preferences" not in st.session_state:
        st.session_state.bol_preferences = {}
    if "results_version" not in st.session_state:
        st.session_state.results_version = 0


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
        key="missing_bols_uploader",
        help=t("missing_help"),
    )
    if missing_file is not None:
        try:
            st.session_state.missing_bols = load_missing_bols(missing_file)
            st.caption(t("missing_loaded", count=len(st.session_state.missing_bols)))
        except Exception as exc:  # noqa: BLE001
            st.session_state.missing_bols = None
            st.error(t("missing_error", error=exc))

    if st.button(
        t("analyze"),
        type="primary",
        disabled=not (api_ready and catalog_ready and pdf_files),
    ):
        client = LLMClient(
            provider=st.session_state.provider,
            api_key=st.session_state.api_key,
            model=st.session_state.model,
        )
        all_rows: list[pd.DataFrame] = []
        progress = st.progress(0.0)
        status = st.empty()

        for i, pdf in enumerate(pdf_files):
            status.info(
                t("processing", name=pdf.name, current=i + 1, total=len(pdf_files))
            )
            try:
                extraction = extract_pdf_text(pdf)
                if extraction.likely_scanned or extraction.char_count == 0:
                    st.warning(t(
                        "scanned", name=pdf.name, chars=extraction.char_count,
                        pages=extraction.page_count
                    ))
                if not extraction.text.strip():
                    st.error(t("no_text", name=pdf.name))
                    progress.progress((i + 1) / len(pdf_files))
                    continue

                result_df = analyze_pdf_text(
                    client=client,
                    pdf_text=extraction.text,
                    catalog=catalog,
                    source_file=pdf.name,
                    bol_preferences=st.session_state.bol_preferences,
                )
                result_df = apply_entry_matches(
                    result_df, st.session_state.missing_bols
                )
                if result_df.empty:
                    st.warning(t("no_bols", name=pdf.name))
                else:
                    all_rows.append(result_df)
                    st.success(t("bol_count", name=pdf.name, count=len(result_df)))
            except Exception as exc:  # noqa: BLE001
                st.error(t("pdf_error", name=pdf.name, error=exc))
            progress.progress((i + 1) / len(pdf_files))

        status.empty()
        if all_rows:
            st.session_state.results = pd.concat(all_rows, ignore_index=True)
            st.session_state.results_version += 1
            st.session_state.show_tsv_fallback = False
            st.session_state.clipboard_tsv = ""
        else:
            st.session_state.results = pd.DataFrame(columns=RESULT_COLUMNS)


def render_results_section() -> None:
    st.subheader(t("results_title"))
    results: pd.DataFrame = st.session_state.results
    if results is None or results.empty:
        st.caption(t("no_results"))
        return
    for column in RESULT_COLUMNS:
        if column not in results.columns:
            results[column] = False if column == "_BOL Choice Required" else ""

    edited = st.data_editor(
        results,
        use_container_width=True,
        num_rows="dynamic",
        column_config={column: None for column in INTERNAL_COLUMNS},
        key=f"results_editor_{st.session_state.results_version}",
    )
    st.session_state.results = edited

    quantity_alerts = edited["Quantity Alert"].astype(str).str.strip()
    alert_count = int((quantity_alerts != "").sum())
    if alert_count:
        st.warning(t("qty_alert", count=alert_count))

    bol_choice_indices = [
        index
        for index, value in edited["_BOL Choice Required"].items()
        if bool(value)
    ]
    if bol_choice_indices:
        with st.expander(t("bol_choice_title"), expanded=True):
            st.caption(t("bol_choice_help"))
            bol_row = st.selectbox(
                t("bol_result"),
                bol_choice_indices,
                format_func=lambda i: t(
                    "row",
                    row=i + 1,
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
        if str(value).strip().casefold() != "matched"
    ]
    if unmatched_indices:
        with st.expander(t("match_title"), expanded=True):
            selected = st.selectbox(
                t("unmatched"),
                unmatched_indices,
                format_func=lambda i: t(
                    "row", row=i + 1, car_id=edited.at[i, "Railcar ID"],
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
                shipper = st.text_input("Shipper")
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
                    edited.at[selected, "Match Status"] = "matched"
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
    render_results_section()


if __name__ == "__main__":
    main()
