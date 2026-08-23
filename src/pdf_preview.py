"""PDF page rendering for the human-in-the-loop review viewer."""

from __future__ import annotations

try:
    import fitz  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - optional dependency
    fitz = None


def preview_available() -> bool:
    return fitz is not None


def render_pdf_page(pdf_bytes: bytes, page_index: int, zoom: float = 1.5) -> bytes:
    """Render a 0-based PDF page to PNG bytes at the given zoom factor."""

    if fitz is None:
        raise RuntimeError("pymupdf is not installed.")

    zoom = max(0.5, min(float(zoom), 4.0))
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        if page_index < 0 or page_index >= doc.page_count:
            raise IndexError(f"Page index {page_index} out of range (0..{doc.page_count - 1})")
        page = doc.load_page(page_index)
        matrix = fitz.Matrix(zoom, zoom)
        pixmap = page.get_pixmap(matrix=matrix, alpha=False)
        return pixmap.tobytes("png")
    finally:
        doc.close()


def pdf_page_count(pdf_bytes: bytes) -> int:
    if fitz is None:
        raise RuntimeError("pymupdf is not installed.")
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        return int(doc.page_count)
    finally:
        doc.close()
