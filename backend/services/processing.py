"""Background processing: multi-page Gemini OCR -> clean -> typeset.

- Pehle 3 page priority: unke batch pehle khatam hote hain, fir baki page.
- Ek Gemini call me kai page (Lite 2, Flash/Hydrogen 4, setting se badal
  sakta hai); call ke beech rate pacing. Clean/typeset alag pool me chalta
  hai, isliye taiyaar page turant done dikhta hai aur agla batch rukta nahi.
- Page cache hit par Gemini call nahi hoti (force reprocess par cache bypass).
- 429 quota / missing key / missing model: naye batch band, job pause,
  ho gaye page done rehte hain, baki pending. Key auto-shift kabhi nahi.
- Cancel flag naye batch rokta hai; chal raha Gemini call beech me nahi rukta.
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


def priority_order(todo: list) -> list:
    """Pehle 3 page pehle, fir baki — dono hisse page number ke order me."""
    ordered = sorted(todo)
    return ordered[:3] + ordered[3:]


def _batch_chunks(todo: list, size: int) -> list:
    """Batch ki list: pehle 3 page wale batch poore pehle, fir baki."""
    size = max(1, int(size or 1))
    ordered = priority_order(todo)
    chunks = []
    for phase in (ordered[:3], ordered[3:]):
        for start in range(0, len(phase), size):
            chunks.append(phase[start:start + size])
    return chunks


def _sample_original_colors(original, regions):
    """Saaf hone se pehle original text ka rang region me rakho."""
    try:
        from PIL import Image
        with Image.open(original) as img:
            w, h = img.size
            for r in regions:
                if r.get("original_text_color") or r.get("preserve_original"):
                    continue
                bbox = (r.get("x", 0) / 1000 * w, r.get("y", 0) / 1000 * h,
                        (r.get("x", 0) + r.get("width", 0)) / 1000 * w,
                        (r.get("y", 0) + r.get("height", 0)) / 1000 * h)
                color = typesetter.sample_text_color(img, bbox)
                if color:
                    r["original_text_color"] = color
    except Exception:
        pass
    return regions


def _finish_page(project: dict, page_no: int, original: Path, regions: list,
                 settings: dict, pacer=None, on_pause=None) -> list:
    """Clean + typeset (regions pehle se taiyaar). Overflow par ek baar
    chhoti translation; wahan 429 aaye to page done rahega, job pause
    on_pause se hoga — key shift nahi."""
    pdir = storage.project_dir(project["id"])
    cleaned = pdf_exporter.page_image_path(pdir, page_no, "cleaned")
    translated = pdf_exporter.page_image_path(pdir, page_no, "translated")
    regions = _sample_original_colors(original, regions)
    image_cleaner.clean_image(original, cleaned, regions, settings)
    regions = typesetter.typeset_image(cleaned, translated, regions, settings)
    overflow = [r for r in regions if r.get("overflow") and r.get("translation")]
    if overflow:
        try:
            api_key, model = manga_ocr.require_active_key_model()
            changed = False
            for r in overflow:
                short = translator.shorten_text(
                    r["translation"], api_key, model, settings,
                    max_chars=max(12, int(len(r["translation"]) * 0.65)),
                    pacer=pacer)
                if short and short != r["translation"]:
                    r["translation"] = short
                    changed = True
            if changed:
                regions = [normalize_region(r, i, settings)
                           for i, r in enumerate(regions)]
                image_cleaner.clean_image(original, cleaned, regions, settings)
                regions = typesetter.typeset_image(cleaned, translated, regions, settings)
        except (QuotaError, ConfigError) as exc:
            if on_pause:
                on_pause(str(exc))
        except Exception:
            pass  # chhota na mile to overflow warning ke saath waisa hi rahe
    return regions


def process_one_page(project: dict, page_no: int, settings: dict,
                     pacer=None, use_cache: bool = True) -> list:
    """OCR + clean + typeset one page. Returns updated regions."""
    pdir = storage.project_dir(project["id"])
    original = pdf_processor.ensure_page_rendered(
        pdir / "original.pdf", pdir / "pages", page_no,
        int(project.get("dpi") or 200))
    regions = manga_ocr.ocr_page(project, page_no, original, settings,
                                 pacer=pacer, use_cache=use_cache)
    return _finish_page(project, page_no, original, regions, settings,
                        pacer=pacer)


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
    regions = _sample_original_colors(original, regions)
    image_cleaner.clean_image(original, cleaned, regions, settings)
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
        pacer = manga_ocr.make_pacer(settings)
        chunks = _batch_chunks(todo, manga_ocr.batch_size(settings))

        def begin(proj):
            proj["status"] = "processing"
            proj["error"] = None
        _update(project_id, begin)

        stop = threading.Event()       # quota/config/cancel par naye batch band
        pause_error = []
        pause_lock = threading.Lock()
        snapshot_lock = threading.Lock()

        def note_pause(message):
            with pause_lock:
                if not pause_error:
                    pause_error.append(message)
            stop.set()

        def set_page(page_no, **fields):
            def mutator(proj, n=page_no):
                for p in proj["pages"]:
                    if p["page"] == n:
                        p.update(fields)
            _update(project_id, mutator)

        def finish_work(page_no, original, regions, cached):
            """Clean/typeset karke page turant done karo (status per page)."""
            set_page(page_no, status="processing", stage="typeset")
            try:
                final = _finish_page(snapshot, page_no, original, regions,
                                     settings, pacer=pacer,
                                     on_pause=note_pause)
            except Exception as exc:
                set_page(page_no, status="failed", stage=None,
                         error=f"Page process nahi hua: {exc}")
                return
            set_page(page_no, status="done", stage=None, regions=final,
                     error=None, cached=bool(cached),
                     from_cache=bool(cached), cache_hit=bool(cached))
            # Agle batch ke context/history ke liye snapshot bhi taaza rakho
            with snapshot_lock:
                for p in snapshot.get("pages", []):
                    if p["page"] == page_no:
                        p["regions"] = final
                        p["status"] = "done"
            try:
                storage.sync_page_files(project_id, page_no)
            except Exception:
                pass  # state save ho gaya; file sync agli baar ho jayega

        pdir = storage.project_dir(project_id)
        with ThreadPoolExecutor(max_workers=_concurrency(),
                                thread_name_prefix="mangasub-finish") as pool:
            futures = []
            for chunk in chunks:
                if stop.is_set() or _cancelled(project_id):
                    break
                rendered = []
                for page_no in chunk:
                    set_page(page_no, status="processing", stage="ocr",
                             error=None, cached=False, from_cache=False,
                             cache_hit=False)
                    try:
                        original = pdf_processor.ensure_page_rendered(
                            pdir / "original.pdf", pdir / "pages", page_no,
                            int(snapshot.get("dpi") or 200))
                        rendered.append((page_no, original))
                    except Exception as exc:
                        set_page(page_no, status="failed", stage=None,
                                 error=f"Page render nahi hua: {exc}")
                if not rendered:
                    continue
                result = manga_ocr.ocr_pages_batch(
                    snapshot, rendered, settings, pacer=pacer,
                    use_cache=not force)
                for page_no, original in rendered:
                    if page_no in result["regions"]:
                        futures.append(pool.submit(
                            finish_work, page_no, original,
                            result["regions"][page_no],
                            result["cached"].get(page_no, False)))
                    elif page_no in result["errors"]:
                        set_page(page_no, status="failed", stage=None,
                                 error=result["errors"][page_no])
                    elif result["pause_error"]:
                        # Limit/config se ruka: error saaf dikhe, resume par
                        # ye page fir chalega (done hi skip hota hai)
                        set_page(page_no, status="failed", stage=None,
                                 error=result["pause_error"])
                    else:
                        set_page(page_no, status="pending", stage=None)
                if result["pause_error"]:
                    note_pause(result["pause_error"])
                    break
            for fut in as_completed(futures):
                fut.result()  # finish_work apna error khud page par likhta hai

        def finish(proj):
            # jo page shuru hi nahi hue wo pending rahein (resume ke liye)
            for p in proj["pages"]:
                if p["status"] == "processing":
                    p["status"] = "pending"
                    p["stage"] = None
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
