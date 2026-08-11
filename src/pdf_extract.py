"""PDF text extraction and scanned-PDF detection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import BinaryIO

from pypdf import PdfReader

# Heuristic: fewer chars than this per page → likely scanned / image-only
MIN_CHARS_PER_PAGE = 40


@dataclass
class PdfExtraction:
    text: str
    page_count: int
    char_count: int
    likely_scanned: bool
    pages: list[str]


def extract_pdf_text(source: str | BinaryIO) -> PdfExtraction:
    reader = PdfReader(source)
    pages: list[str] = []
    for page in reader.pages:
        page_text = page.extract_text() or ""
        pages.append(page_text.strip())

    page_count = len(pages)
    full_text = "\n\n--- PAGE BREAK ---\n\n".join(
        f"[Page {i + 1}]\n{p}" for i, p in enumerate(pages)
    )
    char_count = sum(len(p) for p in pages)
    avg = char_count / page_count if page_count else 0
    likely_scanned = page_count > 0 and avg < MIN_CHARS_PER_PAGE

    return PdfExtraction(
        text=full_text,
        page_count=page_count,
        char_count=char_count,
        likely_scanned=likely_scanned,
        pages=pages,
    )
