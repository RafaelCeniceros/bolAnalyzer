# BOL PDF Analyzer

Plataforma local para analizar Bills of Lading en PDF usando Claude o GPT, con un catálogo cacheado de Supplier / Commodity / Shipper.

## Requisitos

- Python 3.10+
- API key de OpenAI o Anthropic
- Opcional: una app registrada en Microsoft Entra para acceder a OneDrive
- Opcional (recomendado): el binario de [Tesseract OCR](https://github.com/tesseract-ocr/tesseract)
  instalado en el sistema (`brew install tesseract` en macOS) para poder leer PDFs
  escaneados sin capa de texto. Sin este binario, esos PDFs solo mostrarán una
  advertencia y no se procesarán.

## Instalación

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Ejecutar

```bash
streamlit run app.py
```

## Uso

1. En la barra lateral, elige el proveedor (Claude o GPT) y pega tu API key.
   Puedes guardar/actualizar la configuración; provider/model quedan en un archivo
   local ignorado por Git y la API key se guarda en macOS Keychain.
   Usa el toggle **Español / English** para cambiar el idioma de la interfaz.
2. Carga el **Tracking Log** obligatorio desde Excel o pegando A–P y BK por
   separado. La app genera el catálogo activo con combinaciones únicas
   Supplier + Commodity y excluye commodities con `?`. El botón de caché
   permite reemplazar explícitamente `data/catalog.json`.
3. Sube uno o más PDFs de BOL. La app procesa uno, espera la validación humana
   y solo entonces procesa el siguiente con el catálogo actualizado.
4. Revisa cada BOL. Si resuelve un Missing BOL, Supplier y Commodity del
   Tracking Log tienen prioridad; un Commodity con `?` debe confirmarse sin el
   signo antes de guardar.
5. Revisa los resultados finales y:
   - Descarga CSV o Excel
   - Copia al portapapeles (TSV) para pegar en otra hoja
   - Completa manualmente cualquier match faltante para la sesión

Cuando un supplier presenta varias referencias posibles (por ejemplo, **OLIN
REFERENCE NO** y **OLIN ORDER NUMBER**), la aplicación pide seleccionar cuál
usar. Esa selección puede recordarse para el supplier durante la sesión. Los
números de BOL divididos entre líneas del PDF se reconstruyen completos.

## Columnas de salida

| Campo | Ejemplo |
|---|---|
| Railcar ID | GATX |
| Railcar Number | 32672 |
| Railcar Supplier | PILOT |
| Commodity | PILOT B99 |
| Supplier's BOL | 24010700 |
| Shipped QTY (NET) | 180,610 |
| Seal Numbers | 7439857, 7439860 |

El Railcar ID se valida como exactamente cuatro letras y el número como uno a seis dígitos. La cantidad NET prioriza LB, luego GAL, y genera una alerta si no se encuentra ninguna de esas unidades.

## OneDrive (opcional)

La integración es de solo lectura y usa el permiso delegado mínimo
`Files.Read`. La sesión Microsoft se comparte con los usuarios de confianza que
puedan abrir esta instancia local de Streamlit.

1. En [Microsoft Entra admin center](https://entra.microsoft.com), crea un
   **App registration** que acepte únicamente cuentas de tu organización.
2. En **Authentication > Advanced settings**, habilita
   **Allow public client flows**. No crees un client secret.
3. En **API permissions**, agrega **Microsoft Graph > Delegated permissions >
   Files.Read**. Otorga consentimiento administrativo si la política de tu
   organización lo exige.
4. Copia el archivo de ejemplo y completa los IDs mostrados en **Overview**:

   ```bash
   cp .streamlit/secrets.toml.example .streamlit/secrets.toml
   ```

   ```toml
   [onedrive]
   client_id = "APPLICATION-CLIENT-ID"
   tenant_id = "DIRECTORY-TENANT-ID"
   ```

   También puedes usar `ONEDRIVE_CLIENT_ID` y `ONEDRIVE_TENANT_ID`.
5. Reinicia Streamlit, pulsa **Conectar OneDrive**, abre el enlace de Microsoft,
   ingresa el código y completa el inicio de sesión.

El token se guarda mediante `msal-extensions` con cifrado nativo (Keychain en
macOS, DPAPI en Windows o LibSecret en Linux). La app no permite fallback a
texto plano. Usa **Cerrar sesión de OneDrive** para retirar la cuenta del cache.
Desde cada selector puedes cambiar el origen entre archivo local y OneDrive,
navegar carpetas y elegir catálogos, Missing BOLs o PDFs.

## Streamlit Cloud

Local Keychain and Homebrew Tesseract are **not** available on Streamlit Community Cloud.

1. **API key:** In the app → *Manage app* → *Settings* → *Secrets*, paste:

   ```toml
   [llm]
   provider = "claude"
   model = "claude-sonnet-4-20250514"
   api_key = "YOUR-API-KEY"
   ```

   The sidebar **Save** button will not persist the key on Cloud; Secrets are the source of truth.
   See `.streamlit/secrets.toml.example`.

2. **OCR:** This repo includes `packages.txt` with `tesseract-ocr` so Cloud installs the system binary on deploy. Redeploy after pulling that file. Python deps remain in `requirements.txt` (`pymupdf`, `pytesseract`, `Pillow`).

---

## English quick start

This local app analyzes BOL PDFs with Claude or GPT and a cached
Supplier/Commodity/Shipper catalog. Install and run it with:

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```

For scanned PDFs (no extractable text layer), install the
[Tesseract OCR](https://github.com/tesseract-ocr/tesseract) binary
(`brew install tesseract` on macOS) so the app can fall back to local OCR
automatically. Without it, scanned PDFs will only show a warning and won't
be processed.

For optional read-only OneDrive access, register a single-tenant public client
in Microsoft Entra, enable **Allow public client flows**, and add delegated
Microsoft Graph **Files.Read**. Copy `.streamlit/secrets.toml.example` to
`.streamlit/secrets.toml`, fill in the Application (client) ID and Directory
(tenant) ID, then restart the app and use **Connect OneDrive**. No client secret
is used. The encrypted Microsoft session is shared by trusted users of this
local app until **Sign out of OneDrive** is selected.
