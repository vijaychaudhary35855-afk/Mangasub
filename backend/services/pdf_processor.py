"""PDF validation + page-by-page rendering with PyMuPDF.

The whole PDF is never loaded into memory: upload is streamed to disk and
each page is rendered and saved one at a time.
"""
from __future__ import annotations

from pathlib import Path

import fitz  # PyMuPDF


class PdfError(Exception):
    pass


def validate_and_render(pdf_path: Path, pages_dir: Path, dpi: int):
    """Render every page to pages_dir/page-001.png etc.

    Returns list of page dicts (page, width, height, width_pt, height_pt).
    Raises PdfError with a clean message on invalid input.
    """
    with open(pdf_path, "rb") as fh:
        magic = fh.read(5)
    if magic != b"%PDF-":
        raise PdfError("Ye file PDF nahi hai (magic bytes match nahi hue).")
    try:
        doc = fitz.open(str(pdf_path))
    except Exception:
        raise PdfError("PDF khul nahi paya — file kharab ya password-protected ho sakti hai.")
    try:
        if doc.needs_pass:
            raise PdfError("PDF password-protected hai, pehle password hatao.")
        count = doc.page_count
        if count == 0:
            raise PdfError("PDF me koi page nahi hai.")
        pages_dir.mkdir(parents=True, exist_ok=True)
        zoom = dpi / 72.0
        matrix = fitz.Matrix(zoom, zoom)
        pages = []
        for i in range(count):
            page = doc.load_page(i)
            rect = page.rect
            pix = page.get_pixmap(matrix=matrix, alpha=False)
            out = pages_dir / f"page-{i + 1:03d}.png"
            pix.save(str(out))
            pages.append({
                "page": i + 1,
                "status": "pending",
                "regions": [],
                "error": None,
                "width": pix.width,
                "height": pix.height,
                "width_pt": round(rect.width, 2),
                "height_pt": round(rect.height, 2),
            })
            # free pixmap before next page
            del pix
        return pages
    finally:
        doc.close()
