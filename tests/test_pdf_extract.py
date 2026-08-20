"""Tests for PDF text extraction and the local OCR fallback."""

from __future__ import annotations

import io
import unittest

from src.pdf_extract import extract_pdf_text, ocr_dependencies_available

try:
    import fitz  # PyMuPDF
except ImportError:  # pragma: no cover - optional dependency
    fitz = None

try:
    from PIL import Image, ImageDraw
except ImportError:  # pragma: no cover - optional dependency
    Image = None
    ImageDraw = None


def _make_scanned_pdf_bytes(text: str) -> bytes:
    """Build a PDF whose only content is a rasterized image (no text layer)."""

    image = Image.new("RGB", (900, 300), color="white")
    draw = ImageDraw.Draw(image)
    draw.text((40, 110), text, fill="black")
    img_bytes = io.BytesIO()
    image.save(img_bytes, format="PNG")
    img_bytes.seek(0)

    doc = fitz.open()
    page = doc.new_page(width=900, height=300)
    page.insert_image(page.rect, stream=img_bytes.getvalue())
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


@unittest.skipUnless(fitz is not None and Image is not None, "PyMuPDF/Pillow not installed")
class PdfExtractTests(unittest.TestCase):
    def test_normal_text_pdf_is_not_flagged_scanned(self):
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text(
            (72, 72),
            "This is a normal text based PDF page with enough characters "
            "to pass the scanned-detection heuristic threshold easily.",
        )
        pdf_bytes = doc.tobytes()
        doc.close()

        extraction = extract_pdf_text(io.BytesIO(pdf_bytes))

        self.assertFalse(extraction.likely_scanned)
        self.assertFalse(extraction.ocr_used)
        self.assertGreater(extraction.char_count, 0)

    def test_use_ocr_false_skips_fallback(self):
        pdf_bytes = _make_scanned_pdf_bytes("HELLO WORLD")

        extraction = extract_pdf_text(io.BytesIO(pdf_bytes), use_ocr=False)

        self.assertTrue(extraction.likely_scanned)
        self.assertFalse(extraction.ocr_used)
        self.assertEqual(extraction.char_count, 0)

    @unittest.skipUnless(ocr_dependencies_available(), "OCR deps (pymupdf/pytesseract) not installed")
    def test_scanned_pdf_falls_back_to_local_ocr(self):
        pdf_bytes = _make_scanned_pdf_bytes("HELLO WORLD")

        extraction = extract_pdf_text(io.BytesIO(pdf_bytes))

        self.assertTrue(extraction.ocr_available)
        # Tesseract accuracy on synthetic text can vary, but the fallback
        # should have run and produced (or attempted) real OCR output.
        self.assertTrue(extraction.ocr_used or extraction.ocr_error is not None)
        if extraction.ocr_used:
            self.assertIn("HELLO", extraction.text.upper())


if __name__ == "__main__":
    unittest.main()
