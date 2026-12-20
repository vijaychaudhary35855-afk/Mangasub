"""Export: PDF (original page size in points), ZIP of PNGs, compare image."""
from __future__ import annotations

import zipfile
from pathlib import Path

import fitz
from PIL import Image


def page_image_path(project_dir: Path, page_no: int, kind: str) -> Path:
    name = f"page-{page_no:03d}.png"
    if kind == "original":
        return project_dir / "pages" / name
    if kind == "cleaned":
        return project_dir / "cleaned" / name
    return project_dir / "translated" / name


def best_page_image(project_dir: Path, page_no: int) -> Path:
    """Translated if it exists, else original."""
    translated = page_image_path(project_dir, page_no, "translated")
    if translated.exists():
        return translated
    return page_image_path(project_dir, page_no, "original")


def export_pdf(project: dict, project_dir: Path, out_path: Path) -> dict:
    doc = fitz.open()
    translated_count = 0
    try:
        for page in sorted(project["pages"], key=lambda p: p["page"]):
            w_pt = page.get("width_pt") or 595
            h_pt = page.get("height_pt") or 842
            new_page = doc.new_page(width=w_pt, height=h_pt)
            img_path = best_page_image(project_dir, page["page"])
            if page_image_path(project_dir, page["page"], "translated").exists():
                translated_count += 1
            new_page.insert_image(fitz.Rect(0, 0, w_pt, h_pt), filename=str(img_path))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        doc.save(str(out_path), garbage=3, deflate=True)
    finally:
        doc.close()
    return {"translated_pages": translated_count, "total_pages": len(project["pages"])}


def export_zip(project: dict, project_dir: Path, out_path: Path) -> dict:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    translated_count = 0
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for page in sorted(project["pages"], key=lambda p: p["page"]):
            img_path = best_page_image(project_dir, page["page"])
            if page_image_path(project_dir, page["page"], "translated").exists():
                translated_count += 1
            zf.write(img_path, arcname=f"page-{page['page']:03d}.png")
    return {"translated_pages": translated_count, "total_pages": len(project["pages"])}


def export_compare(project_dir: Path, page_no: int, out_path: Path) -> Path:
    original = Image.open(page_image_path(project_dir, page_no, "original")).convert("RGB")
    right_path = best_page_image(project_dir, page_no)
    translated = Image.open(right_path).convert("RGB")
    if translated.size != original.size:
        translated = translated.resize(original.size)
    combined = Image.new("RGB", (original.width * 2, original.height), "white")
    combined.paste(original, (0, 0))
    combined.paste(translated, (original.width, 0))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    combined.save(str(out_path), "PNG")
    return out_path
