# BOL PDF Analyzer

Plataforma local para analizar Bills of Lading en PDF usando Claude o GPT, con un catálogo cacheado de Supplier / Commodity / Shipper.

## Requisitos

- Python 3.10+
- API key de OpenAI o Anthropic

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
   Usa el toggle **English / Español** para cambiar el idioma de la interfaz.
2. Sube un Excel o CSV con columnas **Supplier**, **Commodity**, **Shipper** (A/B/C). Queda en caché hasta que lo actualices y se puede volver a exportar.
3. Opcionalmente, sube un Excel de Missing BOLs. Si `Railcar ID` y `Railcar #` coinciden, la app agrega el `Entry #`.
4. Sube uno o más PDFs de BOL. La app extrae todos los BOL del documento.
5. Revisa la tabla de resultados y:
   - Descarga CSV o Excel
   - Copia al portapapeles (TSV) para pegar en otra hoja
   - Completa manualmente cualquier match faltante y guárdalo en el catálogo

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
