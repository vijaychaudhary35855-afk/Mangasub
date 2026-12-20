from __future__ import annotations

import re
import shutil
import uuid
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Body, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

from models.schemas import GlossaryIn, ProcessIn, RegionsIn, clamp, normalize_region
from services import manga_ocr, pdf_exporter, pdf_processor, processing, storage, translator
from services.translator import GeminiError

router = APIRouter(tags=["projects"])


def _get_project_or_404(project_id: str) -> dict:
    project = storage.load_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project nahi mila.")
    storage.ensure_project_files(project_id)
    return project


def _get_page_or_404(project: dict, page_no: int) -> dict:
    for page in project["pages"]:
        if page["page"] == page_no:
            return page
    raise HTTPException(status_code=404, detail=f"Page {page_no} nahi mila.")


def _summary(project: dict) -> dict:
    pages = project.get("pages", [])
    done = sum(1 for p in pages if p["status"] == "done")
    return {
        "id": project["id"],
        "name": project.get("name"),
        "original_name": project.get("original_name"),
        "filename": project.get("original_name"),
        "status": project.get("status"),
        "error": project.get("error"),
        "dpi": project.get("dpi"),
        "page_count": len(pages),
        "total_pages": len(pages),
        "done_pages": done,
        "translated_pages": done,
        "pending_pages": sum(1 for p in pages if p["status"] in ("pending", "processing")),
        "failed_pages": sum(1 for p in pages if p["status"] == "failed"),
        "progress": {
            "done": done,
            "total": len(pages),
            "percent": round(100.0 * done / len(pages), 1) if pages else 0,
        },
        "created_at": project.get("created_at"),
        "updated_at": project.get("updated_at"),
    }


def _full(project: dict) -> dict:
    data = _summary(project)
    data["pages"] = project.get("pages", [])
    return data


@router.post("/api/projects")
async def create_project(file: UploadFile = File(...), dpi: Optional[int] = Form(None)):
    settings = storage.get_settings()
    use_dpi = int(clamp(dpi, 200, 300)) if dpi else int(settings["dpi"])
    project_id = uuid.uuid4().hex[:16]
    pdir = storage.project_dir(project_id)
    (pdir / "pages").mkdir(parents=True, exist_ok=True)
    (pdir / "cleaned").mkdir(parents=True, exist_ok=True)
    (pdir / "translated").mkdir(parents=True, exist_ok=True)
    original_name = Path(file.filename or "manga.pdf").name
    pdf_path = pdir / "original.pdf"
    try:
        # stream to disk in chunks, never whole file in memory
        with open(pdf_path, "wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
        # Sirf inspect — render background me hoga, upload turant jawab dega
        pages = pdf_processor.inspect_pdf(pdf_path, use_dpi)
    except pdf_processor.PdfError as exc:
        shutil.rmtree(pdir, ignore_errors=True)
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        shutil.rmtree(pdir, ignore_errors=True)
        raise HTTPException(status_code=400, detail=f"PDF upload/process nahi hua: {exc}")
    project = {
        "id": project_id,
        "name": Path(original_name).stem,
        "original_name": original_name,
        "status": "uploaded",
        "error": None,
        "dpi": use_dpi,
        "pages": pages,
        "created_at": storage.now_iso(),
        "updated_at": storage.now_iso(),
    }
    processing._refresh_counts(project)
    storage.save_project(project)
    storage.sync_project_files(project_id)
    pdf_processor.render_all_background(pdf_path, pdir / "pages", len(pages), use_dpi)
    return _full(project)


@router.get("/api/projects")
def list_projects():
    projects = []
    for pid in storage.list_project_ids():
        project = storage.load_project(pid)
        if project:
            projects.append(_summary(project))
    projects.sort(key=lambda p: p.get("created_at") or "", reverse=True)
    return projects


@router.get("/api/projects/{project_id}")
def get_project(project_id: str):
    return _full(_get_project_or_404(project_id))


def _glossary_response(project_id: str, entries: list) -> dict:
    return {"project_id": project_id,
            "glossary": storage.glossary_text(entries),
            "entries": entries}


@router.get("/api/projects/{project_id}/glossary")
def get_glossary(project_id: str):
    _get_project_or_404(project_id)
    return _glossary_response(project_id, storage.get_glossary(project_id))


@router.put("/api/projects/{project_id}/glossary")
def put_glossary(project_id: str, body: GlossaryIn):
    _get_project_or_404(project_id)
    raw = body.entries if body.entries is not None else (
        body.glossary if body.glossary is not None else body.text)
    entries = storage.save_glossary(project_id, raw or [])
    return _glossary_response(project_id, entries)


@router.delete("/api/projects/{project_id}")
def delete_project(project_id: str):
    _get_project_or_404(project_id)
    processing.request_cancel(project_id)
    storage.delete_project_state(project_id)
    shutil.rmtree(storage.project_dir(project_id), ignore_errors=True)
    return {"ok": True}


@router.post("/api/projects/{project_id}/process")
def process_project(project_id: str, body: Optional[ProcessIn] = Body(None)):
    project = _get_project_or_404(project_id)
    pages = body.pages if body else None
    if processing.is_running(project_id):
        return _full(project)
    processing.start_processing(project_id, pages=pages, force=False)
    return _full(_get_project_or_404(project_id))


@router.post("/api/projects/{project_id}/cancel")
def cancel_project(project_id: str):
    project = _get_project_or_404(project_id)
    processing.request_cancel(project_id)
    if not processing.is_running(project_id) and project["status"] == "processing":
        project["status"] = "cancelled"
        for p in project["pages"]:
            if p["status"] == "processing":
                p["status"] = "pending"
        storage.save_project(project)
    return _full(_get_project_or_404(project_id))


@router.post("/api/projects/{project_id}/pages/{page_no}/reprocess")
def reprocess_page(project_id: str, page_no: int):
    project = _get_project_or_404(project_id)
    _get_page_or_404(project, page_no)
    if processing.is_running(project_id):
        raise HTTPException(status_code=409,
                            detail="Processing pehle se chal raha hai, rukne do ya cancel karo.")
    processing.start_processing(project_id, pages=[page_no], force=True)
    return _full(_get_project_or_404(project_id))


@router.put("/api/projects/{project_id}/pages/{page_no}/regions")
def put_regions(project_id: str, page_no: int, body: RegionsIn):
    project = _get_project_or_404(project_id)
    page = _get_page_or_404(project, page_no)
    settings = storage.get_settings()
    old_regions = page.get("regions", [])
    regions = processing.retypeset_page(
        project, page_no, [r.model_dump() for r in body.regions], settings)
    # Naam/translation edit hua ho to glossary khud update ho jaye
    manga_ocr.learn_glossary_from_edit(project_id, old_regions, regions)
    page["regions"] = regions
    page["status"] = "done"
    page["error"] = None
    if all(p["status"] == "done" for p in project["pages"]):
        project["status"] = "completed"
    processing._refresh_counts(project)
    storage.save_project(project)
    storage.sync_page_files(project_id, page_no)
    return page


@router.post("/api/projects/{project_id}/pages/{page_no}/regions/{region_id}/retranslate")
def retranslate_region(project_id: str, page_no: int, region_id: str):
    project = _get_project_or_404(project_id)
    page = _get_page_or_404(project, page_no)
    region = next((r for r in page.get("regions", []) if r["id"] == region_id), None)
    if region is None:
        raise HTTPException(status_code=404, detail="Region nahi mila.")
    if not (region.get("original_text") or "").strip():
        raise HTTPException(status_code=400, detail="Region me original text khaali hai.")
    settings = storage.get_settings()
    try:
        api_key, model = manga_ocr.require_active_key_model()
        context = manga_ocr.previous_context(project, page_no)
        new_translation = translator.retranslate_text(
            region["original_text"], api_key, model, settings, context=context,
            glossary=manga_ocr.glossary(project, page_no,
                                         region["original_text"]))
    except GeminiError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    region["translation"] = new_translation
    regions = processing.retypeset_page(project, page_no, page["regions"], settings)
    page["regions"] = regions
    page["status"] = "done"
    page["error"] = None
    processing._refresh_counts(project)
    storage.save_project(project)
    storage.sync_page_files(project_id, page_no)
    return next(r for r in regions if r["id"] == region_id)


def _ensure_original(project: dict, page_no: int) -> Path:
    pdir = storage.project_dir(project["id"])
    return pdf_processor.ensure_page_rendered(
        pdir / "original.pdf", pdir / "pages", page_no, int(project.get("dpi") or 200))


@router.get("/api/projects/{project_id}/pages/{page_no}/image/{kind}")
def page_image(project_id: str, page_no: int, kind: str):
    project = _get_project_or_404(project_id)
    _get_page_or_404(project, page_no)
    pdir = storage.project_dir(project_id)
    if kind == "thumb":
        path = pdf_processor.ensure_thumbnail(pdir / "original.pdf", pdir / "thumbs", page_no)
        return FileResponse(path, media_type="image/jpeg",
                            headers={"Cache-Control": "public, max-age=86400"})
    if kind not in ("original", "translated", "cleaned"):
        raise HTTPException(status_code=404, detail="Image kind original/translated/cleaned/thumb hi hai.")
    if kind == "original":
        path = _ensure_original(project, page_no)  # lazy render, background ka wait nahi
    else:
        path = pdf_exporter.page_image_path(pdir, page_no, kind)
    if not path.exists():
        raise HTTPException(
            status_code=404,
            detail=f"Page {page_no} ki {kind} image abhi bani nahi hai — pehle process karo.")
    return FileResponse(path, media_type="image/png")


def _export_filename(project: dict, suffix: str) -> str:
    stem = Path(project.get("original_name") or "manga.pdf").stem
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("_") or "manga"
    return f"{stem}{suffix}"


@router.get("/api/projects/{project_id}/export/pdf")
def export_pdf(project_id: str):
    project = _get_project_or_404(project_id)
    pdir = storage.project_dir(project_id)
    for pg in project["pages"]:
        _ensure_original(project, pg["page"])
    filename = _export_filename(project, "_Hinglish.pdf")
    out = pdir / "exports" / filename
    info = pdf_exporter.export_pdf(project, pdir, out)
    headers = {
        "X-Translated-Pages": str(info["translated_pages"]),
        "X-Total-Pages": str(info["total_pages"]),
    }
    if info["translated_pages"] < info["total_pages"]:
        headers["X-MangaSub-Note"] = (
            f"{info['total_pages'] - info['translated_pages']} page translated nahi the, "
            "unki original image use hui hai.")
    return FileResponse(out, media_type="application/pdf",
                        filename=filename, headers=headers)


@router.get("/api/projects/{project_id}/export/zip")
def export_zip(project_id: str):
    project = _get_project_or_404(project_id)
    pdir = storage.project_dir(project_id)
    for pg in project["pages"]:
        _ensure_original(project, pg["page"])
    filename = _export_filename(project, "_Hinglish.zip")
    out = pdir / "exports" / filename
    info = pdf_exporter.export_zip(project, pdir, out)
    headers = {
        "X-Translated-Pages": str(info["translated_pages"]),
        "X-Total-Pages": str(info["total_pages"]),
    }
    return FileResponse(out, media_type="application/zip",
                        filename=filename, headers=headers)


@router.get("/api/projects/{project_id}/export/png/{page_no}")
def export_png(project_id: str, page_no: int):
    project = _get_project_or_404(project_id)
    _get_page_or_404(project, page_no)
    pdir = storage.project_dir(project_id)
    _ensure_original(project, page_no)
    path = pdf_exporter.best_page_image(pdir, page_no)
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Page {page_no} ki image nahi mili.")
    translated = pdf_exporter.page_image_path(pdir, page_no, "translated").exists()
    return FileResponse(
        path, media_type="image/png",
        filename=f"page-{page_no:03d}.png",
        headers={"X-Translated": "true" if translated else "false"})


@router.get("/api/projects/{project_id}/export/compare/{page_no}")
def export_compare(project_id: str, page_no: int):
    project = _get_project_or_404(project_id)
    _get_page_or_404(project, page_no)
    pdir = storage.project_dir(project_id)
    _ensure_original(project, page_no)
    out = pdir / "exports" / f"compare-{page_no:03d}.png"
    pdf_exporter.export_compare(pdir, page_no, out)
    return FileResponse(out, media_type="image/png",
                        filename=f"compare-{page_no:03d}.png")


@router.get("/api/stats")
def stats():
    total_projects = 0
    total_pages = translated = pending = failed = completed = 0
    for pid in storage.list_project_ids():
        project = storage.load_project(pid)
        if not project:
            continue
        total_projects += 1
        if project.get("status") == "completed":
            completed += 1
        for page in project.get("pages", []):
            total_pages += 1
            if page["status"] == "done":
                translated += 1
            elif page["status"] == "failed":
                failed += 1
            else:
                pending += 1
    return {
        "total_projects": total_projects,
        "total_pages": total_pages,
        "translated_pages": translated,
        "pending_pages": pending,
        "failed_pages": failed,
        "completed_projects": completed,
    }
