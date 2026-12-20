"""PDF validation + lazy page rendering with PyMuPDF.

Speed design (Render free, 512MB):
- Upload sirf inspect karta hai (page count + size, ~ms) — turant jawab.
- Page images background me render hoti hain; koi page pehle chahiye ho
  (process/editor) to wahi page on-demand render ho jata hai.
- Thumbnail alag halki JPEG hai, grid ke liye poori PNG nahi jaati.
- PNG compress_level=1: save ~3x tez, size sirf ~6% zyada.
"""
from __future__ import annotations

import threading
from pathlib import Path

import fitz  # PyMuPDF
from PIL import Image

_locks_guard = threading.Lock()
_page_locks: dict = {}


class PdfError(Exception):
    pass


def _page_lock(key) -> threading.Lock:
    with _locks_guard:
        lock = _page_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _page_locks[key] = lock
        return lock


def _open(pdf_path: Path):
    with open(pdf_path, "rb") as fh:
        magic = fh.read(5)
    if magic != b"%PDF-":
        raise PdfError("Ye file PDF nahi hai (magic bytes match nahi hue).")
    try:
        doc = fitz.open(str(pdf_path))
    except Exception:
        raise PdfError("PDF khul nahi paya — file kharab ya password-protected ho sakti hai.")
    if doc.needs_pass:
        doc.close()
        raise PdfError("PDF password-protected hai, pehle password hatao.")
    if doc.page_count == 0:
        doc.close()
        raise PdfError("PDF me koi page nahi hai.")
    return doc


def inspect_pdf(pdf_path: Path, dpi: int) -> list:
    """Validate + page metadata bina render kiye. Upload ke liye."""
    doc = _open(pdf_path)
    try:
        zoom = dpi / 72.0
        pages = []
        for i in range(doc.page_count):
            rect = doc.load_page(i).rect
            pages.append({
                "page": i + 1,
                "status": "pending",
                "regions": [],
                "error": None,
                "width": round(rect.width * zoom),
                "height": round(rect.height * zoom),
                "width_pt": round(rect.width, 2),
                "height_pt": round(rect.height, 2),
            })
        return pages
    finally:
        doc.close()


def _render_page_png(pdf_path: Path, page_no: int, out: Path, dpi: int) -> Path:
    doc = _open(pdf_path)
    try:
        page = doc.load_page(page_no - 1)
        zoom = dpi / 72.0
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        del pix
    finally:
        doc.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".png.tmp")
    img.save(str(tmp), "PNG", compress_level=1)
    tmp.replace(out)
    return out


def ensure_page_rendered(pdf_path: Path, pages_dir: Path, page_no: int, dpi: int) -> Path:
    """Original page PNG pakka karo — hai to wahi, nahi to abhi render."""
    out = pages_dir / f"page-{page_no:03d}.png"
    if out.exists():
        return out
    with _page_lock((str(pdf_path), page_no)):
        if out.exists():
            return out
        return _render_page_png(pdf_path, page_no, out, dpi)


def ensure_thumbnail(pdf_path: Path, thumbs_dir: Path, page_no: int,
                     max_width: int = 360) -> Path:
    """Halki JPEG thumbnail (grid ke liye), cache ke saath."""
    out = thumbs_dir / f"page-{page_no:03d}.jpg"
    if out.exists():
        return out
    with _page_lock((str(pdf_path), f"thumb-{page_no}")):
        if out.exists():
            return out
        doc = _open(pdf_path)
        try:
            page = doc.load_page(page_no - 1)
            zoom = max_width / max(1.0, page.rect.width)
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            del pix
        finally:
            doc.close()
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".jpg.tmp")
        img.save(str(tmp), "JPEG", quality=80)
        tmp.replace(out)
        return out


def render_all_background(pdf_path: Path, pages_dir: Path, page_count: int, dpi: int) -> None:
    """Background thread: saare page ek-ek karke render (upload block nahi)."""
    def _work():
        for page_no in range(1, page_count + 1):
            try:
                ensure_page_rendered(pdf_path, pages_dir, page_no, dpi)
            except Exception:
                pass  # on-demand render fir try karega
    threading.Thread(target=_work, daemon=True, name="mangasub-render").start()


def validate_and_render(pdf_path: Path, pages_dir: Path, dpi: int):
    """Purana synchronous tareeka (compat ke liye rakha hai)."""
    pages = inspect_pdf(pdf_path, dpi)
    for page in pages:
        ensure_page_rendered(pdf_path, pages_dir, page["page"], dpi)
    return pages


# ------------------------------------------------------- manhwa long strip
def is_long_strip(width: int, height: int) -> bool:
    """Lambe manhwa strip page ki pehchan: height/width ratio zyada.

    Aam manga page ~1.4 ratio hota hai; 2.5 se upar aur height 2000px se
    zyada ho to ek image me text bahut chhota pad jayega, tile karna padega.
    """
    if not width or not height:
        return False
    return height >= 2000 and (height / float(width)) >= 2.5


def tile_ranges(height: int, tile_h: int = 1750, overlap: int = 350) -> list:
    """[(y0, y1), ...] — 1500-2000px tile, 300-400px overlap.

    Overlap isliye taaki tile kinare par kata bubble dusre tile me poora
    dikhe; duplicate region baad me hata diye jate hain. Aakhiri tile
    chhota na bane isliye uska start peeche khiska dete hain.
    """
    height = int(height)
    tile_h = max(1500, min(2000, int(tile_h)))
    overlap = max(300, min(400, int(overlap)))
    if height <= tile_h:
        return [(0, height)]
    step = tile_h - overlap
    ranges = []
    y0 = 0
    while y0 + tile_h < height:
        ranges.append((y0, y0 + tile_h))
        y0 += step
    last = (max(0, height - tile_h), height)
    if ranges and height - ranges[-1][0] <= tile_h + overlap:
        ranges[-1] = last  # aakhiri tile lagbhag wahi hai, duplicate mat banao
    elif not ranges or ranges[-1] != last:
        ranges.append(last)
    return ranges
