"""Background processing: OCR -> clean -> typeset, page by page.

- Runs in a daemon thread; progress is written to state.json after each page.
- Done pages are skipped on resume (reprocess forces a single page).
- 429 quota / missing key / missing model: job pauses with a clean error.
  We NEVER auto-switch to another API key.
- Cancel flag stops the loop between pages.
"""
from __future__ import annotations

import threading
from pathlib import Path

from models.schemas import normalize_region
from services import image_cleaner, manga_ocr, pdf_exporter, storage, typesetter
from services.translator import ConfigError, GeminiError, QuotaError

_threads = {}
_cancel = set()
_registry_lock = threading.Lock()
_state_lock = threading.RLock()


def is_running(project_id: str) -> bool:
    with _registry_lock:
        t = _threads.get(project_id)
        return bool(t and t.is_alive())


def request_cancel(project_id: str) -> None:
    with _registry_lock:
        _cancel.add(project_id)


def _cancelled(project_id: str) -> bool:
    with _registry_lock:
        return project_id in _cancel


def start_processing(project_id: str, pages=None, force: bool = False) -> bool:
    """Start background thread. Returns False if already running."""
    with _registry_lock:
        t = _threads.get(project_id)
        if t and t.is_alive():
            return False
        _cancel.discard(project_id)
        thread = threading.Thread(
            target=_run, args=(project_id, pages, force), daemon=True,
            name=f"mangasub-{project_id}")
        _threads[project_id] = thread
        thread.start()
        return True


def _update(project_id: str, mutator):
    with _state_lock:
        project = storage.load_project(project_id)
        if project is None:
            return None
        mutator(project)
        _refresh_counts(project)
        storage.save_project(project)
        return project


def _refresh_counts(project: dict) -> None:
    pages = project.get("pages", [])
    done = sum(1 for p in pages if p["status"] == "done")
    project["page_count"] = len(pages)
    project["total_pages"] = len(pages)
    project["done_pages"] = done
    project["translated_pages"] = done
    project["pending_pages"] = sum(1 for p in pages if p["status"] in ("pending", "processing"))
    project["failed_pages"] = sum(1 for p in pages if p["status"] == "failed")
    project["progress"] = {
        "done": done,
        "total": len(pages),
        "percent": round(100.0 * done / len(pages), 1) if pages else 0,
    }


def process_one_page(project: dict, page_no: int, settings: dict) -> list:
    """OCR + clean + typeset one page. Returns updated regions."""
    pdir = storage.project_dir(project["id"])
    original = pdf_exporter.page_image_path(pdir, page_no, "original")
    cleaned = pdf_exporter.page_image_path(pdir, page_no, "cleaned")
    translated = pdf_exporter.page_image_path(pdir, page_no, "translated")
    regions = manga_ocr.ocr_page(project, page_no, original, settings)
    image_cleaner.clean_image(original, cleaned, regions)
    regions = typesetter.typeset_image(cleaned, translated, regions, settings)
    return regions


def retypeset_page(project: dict, page_no: int, regions: list, settings: dict) -> list:
    """Re-clean from original + re-typeset with given regions (manual edits)."""
    pdir = storage.project_dir(project["id"])
    original = pdf_exporter.page_image_path(pdir, page_no, "original")
    cleaned = pdf_exporter.page_image_path(pdir, page_no, "cleaned")
    translated = pdf_exporter.page_image_path(pdir, page_no, "translated")
    regions = [normalize_region(r, i, settings) for i, r in enumerate(regions)]
    image_cleaner.clean_image(original, cleaned, regions)
    regions = typesetter.typeset_image(cleaned, translated, regions, settings)
    return regions


def _run(project_id: str, pages, force: bool) -> None:
    try:
        project = storage.load_project(project_id)
        if project is None:
            return
        settings = storage.get_settings()
        all_pages = [p["page"] for p in project["pages"]]
        selected = [p for p in (pages or all_pages) if p in all_pages]

        def begin(proj):
            proj["status"] = "processing"
            proj["error"] = None
        _update(project_id, begin)

        for page_no in selected:
            if _cancelled(project_id):
                def on_cancel(proj):
                    proj["status"] = "cancelled"
                    for p in proj["pages"]:
                        if p["status"] == "processing":
                            p["status"] = "pending"
                _update(project_id, on_cancel)
                return
            project = storage.load_project(project_id)
            page = next(p for p in project["pages"] if p["page"] == page_no)
            if page["status"] == "done" and not force:
                continue  # resume: skip finished pages

            def mark_processing(proj, n=page_no):
                for p in proj["pages"]:
                    if p["page"] == n:
                        p["status"] = "processing"
                        p["error"] = None
            _update(project_id, mark_processing)

            try:
                regions = process_one_page(project, page_no, settings)
            except (QuotaError, ConfigError) as exc:
                # Pause the whole job; never auto-switch keys.
                def on_pause(proj, n=page_no, msg=str(exc)):
                    proj["status"] = "paused"
                    proj["error"] = msg
                    for p in proj["pages"]:
                        if p["page"] == n:
                            p["status"] = "failed"
                            p["error"] = msg
                _update(project_id, on_pause)
                return
            except GeminiError as exc:
                def on_fail(proj, n=page_no, msg=str(exc)):
                    for p in proj["pages"]:
                        if p["page"] == n:
                            p["status"] = "failed"
                            p["error"] = msg
                _update(project_id, on_fail)
                continue
            except Exception as exc:  # cleaner/typesetter/IO
                def on_fail2(proj, n=page_no, msg=f"Page process nahi hua: {exc}"):
                    for p in proj["pages"]:
                        if p["page"] == n:
                            p["status"] = "failed"
                            p["error"] = msg
                _update(project_id, on_fail2)
                continue

            def mark_done(proj, n=page_no, regs=regions):
                for p in proj["pages"]:
                    if p["page"] == n:
                        p["status"] = "done"
                        p["regions"] = regs
                        p["error"] = None
            _update(project_id, mark_done)

        def finish(proj):
            statuses = [p["status"] for p in proj["pages"]]
            if all(s == "done" for s in statuses):
                proj["status"] = "completed"
                proj["error"] = None
            elif any(s == "failed" for s in statuses) and not any(
                    s in ("pending", "processing") for s in statuses):
                proj["status"] = "failed"
                proj["error"] = "Kuch pages fail hue — page par error dekho aur reprocess karo."
            else:
                proj["status"] = "paused"
        _update(project_id, finish)
    finally:
        with _registry_lock:
            _cancel.discard(project_id)
