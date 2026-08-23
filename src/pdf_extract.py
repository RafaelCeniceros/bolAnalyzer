"""PDF text extraction, scanned-PDF detection, and local OCR fallback."""

from __future__ import annotations

from dataclasses import dataclass
from typing import BinaryIO

from pypdf import PdfReader

try:  # PyMuPDF: renders PDF pages to images without external binaries.
    import fitz  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - optional dependency
    fitz = None

try:  # pytesseract: thin wrapper around the local Tesseract OCR binary.
    import pytesseract
    from PIL import Image
except ImportError:  # pragma: no cover - optional dependency
    pytesseract = None
    Image = None

# Heuristic: fewer chars than this per page → likely scanned / image-only
MIN_CHARS_PER_PAGE = 40
OCR_RENDER_DPI = 300


@dataclass
class PdfExtraction:
    text: str
    page_count: int
    char_count: int
    likely_scanned: bool
    pages: list[str]
    ocr_used: bool = False
    ocr_available: bool = True
    ocr_error: str | None = None


def ocr_dependencies_available() -> bool:
    if fitz is None or pytesseract is None or Image is None:
        return False
    try:
        version = pytesseract.get_tesseract_version()
    except Exception:  # noqa: BLE001 - binary missing or not on PATH
        return False
    return bool(version)


def _read_bytes(source: str | BinaryIO) -> bytes:
    if isinstance(source, str):
        with open(source, "rb") as handle:
            return handle.read()
    if hasattr(source, "read"):
        source.seek(0)
        data = source.read()
        source.seek(0)
        return data
    raise TypeError(f"Unsupported PDF source type: {type(source)!r}")


def _ocr_pages(pdf_bytes: bytes, page_indices: list[int]) -> dict[int, str]:
    """OCR the given 0-based page indices using PyMuPDF (render) + pytesseract."""

    if not ocr_dependencies_available():
        raise RuntimeError("pymupdf/pytesseract are not installed.")

    results: dict[int, str] = {}
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        zoom = OCR_RENDER_DPI / 72
        matrix = fitz.Matrix(zoom, zoom)
        for idx in page_indices:
            if idx >= doc.page_count:
                continue
            page = doc.load_page(idx)
            pixmap = page.get_pixmap(matrix=matrix, colorspace=fitz.csGRAY)
            image = Image.frombytes("L", (pixmap.width, pixmap.height), pixmap.samples)
            text = pytesseract.image_to_string(image)
            results[idx] = text.strip()
    finally:
        doc.close()
    return results


def extract_pdf_text(source: str | BinaryIO, use_ocr: bool = True) -> PdfExtraction:
    """Extract text from a PDF, falling back to local OCR for scanned pages.

    When the embedded-text layer is missing or too sparse (likely a scanned
    page), each affected page is rendered to an image and run through the
    local Tesseract OCR engine (via pytesseract) as a best-effort fallback.
    """

    reader = PdfReader(source)
    pages: list[str] = [(page.extract_text() or "").strip() for page in reader.pages]
    page_count = len(pages)

    def _recompute_scanned_flag() -> tuple[int, bool]:
        char_total = sum(len(p) for p in pages)
        avg = char_total / page_count if page_count else 0
        return char_total, page_count > 0 and avg < MIN_CHARS_PER_PAGE

    char_count, likely_scanned = _recompute_scanned_flag()

    ocr_used = False
    ocr_available = ocr_dependencies_available()
    ocr_error: str | None = None

    if use_ocr and likely_scanned and page_count:
        weak_pages = [i for i, p in enumerate(pages) if len(p) < MIN_CHARS_PER_PAGE]
        if not ocr_available:
            ocr_error = "OCR local no disponible: instala pymupdf, pytesseract y el binario tesseract."
        else:
            try:
                pdf_bytes = _read_bytes(source)
                ocr_results = _ocr_pages(pdf_bytes, weak_pages)
                for idx, ocr_text in ocr_results.items():
                    if len(ocr_text) > len(pages[idx]):
                        pages[idx] = ocr_text
                        ocr_used = True
            except Exception as exc:  # noqa: BLE001 - surface OCR failure, don't crash the app
                ocr_error = str(exc)

    char_count, likely_scanned = _recompute_scanned_flag()

    full_text = "\n\n--- PAGE BREAK ---\n\n".join(
        f"[Page {i + 1}]\n{p}" for i, p in enumerate(pages)
    )

    return PdfExtraction(
        text=full_text,
        page_count=page_count,
        char_count=char_count,
        likely_scanned=likely_scanned,
        pages=pages,
        ocr_used=ocr_used,
        ocr_available=ocr_available,
        ocr_error=ocr_error,
    )
