"""Background processing: OCR -> clean -> typeset, pages parallel.

- 3 page ek saath chalte hain (MANGASUB_CONCURRENCY se 1-4). Gemini call
  hi sabse bada time hai, isliye serial ke muqable ~3x tez. Free limit ka
  dhyaan: 3 se zyada parallel free RPM ko jaldi takra sakta hai.
- Runs in a daemon thread; progress is written to state.json after each page.
- Done pages are skipped on resume (reprocess forces a single page).
- 429 quota / missing key / missing model: naye page shuru hona band,
  job pause. We NEVER auto-switch to another API key.
- Cancel flag stops new pages; chal raha Gemini call beech me nahi rukta.
"""
from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from models.schemas import normalize_region
from services import (image_cleaner, manga_ocr, ocr_boxes, panel_safe, pdf_exporter,
                      pdf_processor, storage, translator, typesetter)
from services.translator import ConfigError, GeminiError, QuotaError


def _concurrency() -> int:
    try:
        return max(1, min(4, int(os.environ.get("MANGASUB_CONCURRENCY", "3"))))
    except Exception:
        return 3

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
    # Page background render se pehle chahiye ho to yahi render kar lo
    original = pdf_processor.ensure_page_rendered(
        pdir / "original.pdf", pdir / "pages", page_no,
        int(project.get("dpi") or 200))
    cleaned = pdf_exporter.page_image_path(pdir, page_no, "cleaned")
    translated = pdf_exporter.page_image_path(pdir, page_no, "translated")
    regions = manga_ocr.ocr_page(project, page_no, original, settings)
    image_cleaner.clean_image(original, cleaned, regions)
    regions = typesetter.typeset_image(cleaned, translated, regions, settings)
    # Bubble me fit na ho to ek baar chhoti translation mango, fir dobara likho
    overflow = [r for r in regions if r.get("overflow") and r.get("translation")]
    if overflow:
        try:
            api_key, model = manga_ocr.require_active_key_model()
            changed = False
            for r in overflow:
                short = translator.shorten_text(
                    r["translation"], api_key, model, settings,
                    max_chars=max(12, int(len(r["translation"]) * 0.65)))
                if short and short != r["translation"]:
                    r["translation"] = short
                    changed = True
            if changed:
                regions = [normalize_region(r, i, settings)
                           for i, r in enumerate(regions)]
                image_cleaner.clean_image(original, cleaned, regions)
                regions = typesetter.typeset_image(cleaned, translated, regions, settings)
        except Exception:
            pass  # chhota na mile to overflow warning ke saath waisa hi rahe
    return regions


def retypeset_page(project: dict, page_no: int, regions: list, settings: dict) -> list:
    """Re-clean from original + re-typeset with given regions (manual edits)."""
    pdir = storage.project_dir(project["id"])
    original = pdf_processor.ensure_page_rendered(
        pdir / "original.pdf", pdir / "pages", page_no,
        int(project.get("dpi") or 200))
    cleaned = pdf_exporter.page_image_path(pdir, page_no, "cleaned")
    translated = pdf_exporter.page_image_path(pdir, page_no, "translated")
    regions = [normalize_region(r, i, settings) for i, r in enumerate(regions)]
    # Editor se aaye box par bhi panel suraksha: bubble seema asal wali rakho
    # (user ne box khisakaya ho to safe_clean dobara napo, preserve waisa hi)
    for r in regions:
        if not r.get("preserve_original"):
            r["safe_clean"] = None
    # Editor ke dheele box ko bhi OCR line se tight karo, warna cleaner
    # bubble border ko akshar samajh kar mita sakta hai
    regions = ocr_boxes.match_regions(
        regions, ocr_boxes.detect_lines(original, settings))
    regions = panel_safe.refine_regions(original, regions, settings)
    regions = [normalize_region(r, i, settings) for i, r in enumerate(regions)]
    image_cleaner.clean_image(original, cleaned, regions)
    regions = typesetter.typeset_image(cleaned, translated, regions, settings)
    return regions


def _run(project_id: str, pages, force: bool) -> None:
    try:
        project = storage.load_project(project_id)
        if project is None:
            return
        storage.ensure_project_files(project_id)
        settings = storage.get_settings()
        all_pages = [p["page"] for p in project["pages"]]
        selected = [p for p in (pages or all_pages) if p in all_pages]
        done_before = {p["page"] for p in project["pages"] if p["status"] == "done"}
        todo = [n for n in selected if force or n not in done_before]
        # Context/glossary ke liye shuru wala snapshot: parallel me pichhla
        # page hamesha taiyaar nahi hota, ye uski keemat hai (speed ke badle).
        snapshot = project

        def begin(proj):
            proj["status"] = "processing"
            proj["error"] = None
        _update(project_id, begin)

        stop = threading.Event()       # quota/config/cancel par naye page band
        pause_error = []
        pause_lock = threading.Lock()

        def work(page_no):
            if stop.is_set() or _cancelled(project_id):
                return page_no, "skipped", None
            def mark_processing(proj, n=page_no):
                for p in proj["pages"]:
                    if p["page"] == n:
                        p["status"] = "processing"
                        p["error"] = None
            _update(project_id, mark_processing)
            try:
                regions = process_one_page(snapshot, page_no, settings)
            except (QuotaError, ConfigError) as exc:
                with pause_lock:
                    if not pause_error:
                        pause_error.append(str(exc))
                stop.set()
                return page_no, "pause", str(exc)
            except GeminiError as exc:
                return page_no, "failed", str(exc)
            except Exception as exc:
                return page_no, "failed", f"Page process nahi hua: {exc}"
            def mark_done(proj, n=page_no, regs=regions):
                for p in proj["pages"]:
                    if p["page"] == n:
                        p["status"] = "done"
                        p["regions"] = regs
                        p["error"] = None
            _update(project_id, mark_done)
            try:
                storage.sync_page_files(project_id, page_no)
            except Exception:
                pass  # state save ho gaya; file sync agli baar ho jayega
            return page_no, "done", None

        if todo:
            with ThreadPoolExecutor(max_workers=_concurrency(),
                                    thread_name_prefix="mangasub-page") as pool:
                futures = [pool.submit(work, n) for n in todo]
                for fut in as_completed(futures):
                    page_no, outcome, msg = fut.result()
                    if outcome in ("failed", "pause"):
                        def mark_failed(proj, n=page_no, m=msg):
                            for p in proj["pages"]:
                                if p["page"] == n and p["status"] != "done":
                                    p["status"] = "failed"
                                    p["error"] = m
                        _update(project_id, mark_failed)
                    elif outcome == "skipped":
                        def mark_pending(proj, n=page_no):
                            for p in proj["pages"]:
                                if p["page"] == n and p["status"] == "processing":
                                    p["status"] = "pending"
                        _update(project_id, mark_pending)

        def finish(proj):
            # jo page shuru hi nahi hue wo pending rahein (resume ke liye)
            for p in proj["pages"]:
                if p["status"] == "processing":
                    p["status"] = "pending"
            if _cancelled(project_id):
                proj["status"] = "cancelled"
                return
            if pause_error:
                proj["status"] = "paused"
                proj["error"] = pause_error[0]
                return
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
