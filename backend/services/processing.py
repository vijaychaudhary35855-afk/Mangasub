"""Background processing: multi-page Gemini OCR -> clean -> typeset.

- Pehle 3 page priority: unke batch pehle khatam hote hain, fir baki page.
- Ek Gemini call me kai page (Lite 2, Flash/Hydrogen 4, setting se badal
  sakta hai); call ke beech rate pacing. Clean/typeset alag pool me chalta
  hai, isliye taiyaar page turant done dikhta hai aur agla batch rukta nahi.
- Page cache hit par Gemini call nahi hoti (force reprocess par cache bypass).
- 429 quota / missing key / missing model: naye batch band, job pause,
  ho gaye page done rehte hain, baki pending. Key auto-shift kabhi nahi.
- Cancel flag naye batch rokta hai; chal raha Gemini call beech me nahi rukta.
- Restart par atka job: watchdog (startup + har 2 minute) status
  "processing" wala project jo is process me chal nahi raha, use resume
  karta hai. Done page skip hote hain. Baar-baar auto-resume par cap hai
  taaki RAM se marne wala job restart-loop me quota na khaye.
- Render (512MB) par finish pool 1 — bhaari kaam serial, RAM halki.
"""
from __future__ import annotations

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from models.schemas import normalize_region
from services import (image_cleaner, manga_ocr, ocr_boxes, panel_safe, pdf_exporter,
                      pdf_processor, runtime_guard, storage, translator,
                      typesetter)
from services.runtime_guard import log_stage, log_warn
from services.translator import ConfigError, GeminiError, QuotaError

# Atka job kitni der purana ho to pakka atka mano (watchdog isse pehle
# bhi resume karta hai agar job is process me chal hi nahi raha).
STALE_AFTER_S = 120.0
# Auto-resume cap: isse zyada baar khud uth kar bhi na chale to pause
# karke saaf error do; manual resume phir bhi chalega.
MAX_AUTO_RESUMES = 5
# Ek page-batch (Gemini + retry) ki kul seema; isse zyada atke to pause.
BATCH_DEADLINE_S = 300.0


def _concurrency() -> int:
    if runtime_guard.is_render():
        return 1  # 512MB RAM: finish (clean/typeset/model) serial hi
    try:
        return max(1, min(4, int(os.environ.get("MANGASUB_CONCURRENCY", "3"))))
    except Exception:
        return 3

_threads = {}
_cancel = set()
_registry_lock = threading.Lock()
_state_lock = threading.RLock()
_watchdog_started = False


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
        log_stage(f"job thread start project={project_id}")
        return True


def _update(project_id: str, mutator):
    """State badal kar turant save karo. Save fail ho to job nahi marega:
    error log hoga, agle stage/heartbeat par save dobara try hoga.
    save_project updated_at taaza karta hai — yahi heartbeat hai."""
    with _state_lock:
        try:
            project = storage.load_project(project_id)
        except Exception as exc:
            log_warn(f"project load fail project={project_id} error={exc}")
            return None
        if project is None:
            return None
        mutator(project)
        _refresh_counts(project)
        try:
            storage.save_project(project)
        except Exception as exc:
            log_warn(f"project save fail (job chalega) "
                     f"project={project_id} error={exc}")
        return project


def _touch_heartbeat(project_id: str) -> None:
    """Sirf updated_at taaza karo (status processing ho tabhi)."""
    def mutator(proj):
        pass  # save_project updated_at khud taaza kar deta hai
    with _state_lock:
        try:
            project = storage.load_project(project_id)
        except Exception:
            return
        if not project or project.get("status") != "processing":
            return
    _update(project_id, mutator)


def _heartbeat_loop(project_id: str, stop: threading.Event) -> None:
    """Job chalte waqt har ~30s updated_at taaza — lamba Gemini call
    chale tab bhi bahar se job zinda dikhe, atka na lage."""
    try:
        interval = max(5.0, float(os.environ.get("MANGASUB_HEARTBEAT_S", "30")))
    except Exception:
        interval = 30.0
    while not stop.wait(interval):
        if not is_running(project_id):
            return
        _touch_heartbeat(project_id)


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


def _updated_age_s(project: dict, now: datetime = None):
    """updated_at kitna purana hai (second); na mile to None (= atka)."""
    raw = project.get("updated_at")
    if not raw:
        return None
    try:
        stamp = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return ((now or datetime.now(timezone.utc)) - stamp).total_seconds()
    except Exception:
        return None


def resume_stale_jobs(stale_after_s: float = STALE_AFTER_S) -> list:
    """Atke hue "processing" job resume karo; resumed id ki list do.

    Shart: status processing hai aur job is process me chal nahi raha
    (restart ke baad thread mar chuka hota hai) — updated_at purana ho
    ya na ho, chal nahi raha matlab atka hai. Done page _run skip karta
    hai. Auto-resume cap paar ho to job pause + saaf error (restart-loop
    se quota bachao); manual resume phir bhi chalega.
    """
    resumed = []
    try:
        project_ids = storage.list_project_ids()
    except Exception as exc:
        log_warn(f"watchdog: project list nahi mili error={exc}")
        return resumed
    for project_id in project_ids:
        try:
            if is_running(project_id):
                continue
            project = storage.load_project(project_id)
            if not project or project.get("status") != "processing":
                continue
            age = _updated_age_s(project)
            done = sum(1 for p in project.get("pages", [])
                       if p.get("status") == "done")
            total = len(project.get("pages", []))
            if int(project.get("auto_resume_count") or 0) >= MAX_AUTO_RESUMES:
                def pause(proj):
                    proj["status"] = "paused"
                    proj["error"] = (
                        "Job baar-baar ruk gaya (server restart/RAM ho "
                        "sakta hai), isliye auto-resume rok diya hai. "
                        "Process dabakar manual resume karo; ho gaye page "
                        "skip ho jayenge.")
                    for p in proj.get("pages", []):
                        if p.get("status") == "processing":
                            p["status"] = "pending"
                            p["stage"] = None
                _update(project_id, pause)
                log_warn(f"watchdog: auto-resume cap paar, job pause "
                         f"project={project_id} done={done}/{total}")
                continue
            log_stage(f"watchdog: atka job resume project={project_id} "
                      f"done={done}/{total} updated_age_s="
                      f"{'?' if age is None else round(age)} "
                      f"stale_after_s={stale_after_s}")
            def bump(proj):
                proj["auto_resume_count"] = int(
                    proj.get("auto_resume_count") or 0) + 1
            _update(project_id, bump)
            if start_processing(project_id):
                resumed.append(project_id)
        except Exception as exc:
            log_warn(f"watchdog: project check fail "
                     f"project={project_id} error={exc}")
    return resumed


def start_watchdog() -> bool:
    """Startup par turant ek check, fir har 2 minute (daemon thread).

    MANGASUB_WATCHDOG=0 se band. Interval MANGASUB_WATCHDOG_S se badle.
    """
    global _watchdog_started
    if os.environ.get("MANGASUB_WATCHDOG", "1") == "0":
        log_stage("watchdog band hai (MANGASUB_WATCHDOG=0)")
        return False
    with _registry_lock:
        if _watchdog_started:
            return False
        _watchdog_started = True
    try:
        interval = max(10.0, float(os.environ.get("MANGASUB_WATCHDOG_S", "120")))
    except Exception:
        interval = 120.0

    def loop():
        log_stage(f"watchdog start interval_s={interval} "
                  f"render={runtime_guard.is_render()}")
        while True:
            try:
                resume_stale_jobs()
            except Exception as exc:  # watchdog kabhi mare nahi
                log_warn(f"watchdog check fail error={exc}")
            time.sleep(interval)

    threading.Thread(target=loop, daemon=True,
                     name="mangasub-watchdog").start()
    return True


def priority_order(todo: list) -> list:
    """Pehle 3 page pehle, fir baki — dono hisse page number ke order me."""
    ordered = sorted(todo)
    return ordered[:3] + ordered[3:]


def _batch_chunks(todo: list, size: int) -> list:
    """Batch ki list: pehla batch chhota (1-2 page) taaki pehla result
    jaldi dikhe, fir pehle-3 priority wala bacha page, fir baki batch."""
    size = max(1, int(size or 1))
    ordered = priority_order(todo)
    if not ordered:
        return []
    first_n = min(2, size, len(ordered))
    chunks = [ordered[:first_n]]
    rest = ordered[first_n:]
    priority_rest = rest[:max(0, 3 - first_n)]
    if priority_rest:
        chunks.append(priority_rest)
        rest = rest[len(priority_rest):]
    for start in range(0, len(rest), size):
        chunks.append(rest[start:start + size])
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
    heartbeat_stop = threading.Event()
    started = time.monotonic()
    try:
        project = storage.load_project(project_id)
        if project is None:
            log_warn(f"job start fail: project nahi mila project={project_id}")
            return

        def begin(proj):
            proj["status"] = "processing"
            proj["error"] = None
        _update(project_id, begin)
        threading.Thread(target=_heartbeat_loop,
                         args=(project_id, heartbeat_stop), daemon=True,
                         name=f"mangasub-heartbeat-{project_id}").start()
        try:
            storage.ensure_project_files(project_id)
        except Exception as exc:
            # File sync fail ho to bhi aage badho; render fail hoga to
            # page par saaf error aayega, poora job nahi marega.
            log_warn(f"ensure_project_files fail project={project_id} "
                     f"error={exc}")
        try:
            settings = storage.get_settings()
        except Exception as exc:
            log_warn(f"settings load fail, default chalega "
                     f"project={project_id} error={exc}")
            from models.schemas import DEFAULT_SETTINGS
            settings = dict(DEFAULT_SETTINGS)
        all_pages = [p["page"] for p in project["pages"]]
        selected = [p for p in (pages or all_pages) if p in all_pages]
        done_before = {p["page"] for p in project["pages"] if p["status"] == "done"}
        todo = [n for n in selected if force or n not in done_before]
        # Context/glossary ke liye shuru wala snapshot: parallel me pichhla
        # page hamesha taiyaar nahi hota, ye uski keemat hai (speed ke badle).
        snapshot = project
        pacer = manga_ocr.make_pacer(settings)
        chunks = _batch_chunks(todo, manga_ocr.batch_size(settings))
        log_stage(f"job start project={project_id} total={len(all_pages)} "
                  f"todo={len(todo)} done_skip={len(done_before & set(selected))} "
                  f"force={force} batches={[len(c) for c in chunks]} "
                  f"finish_workers={_concurrency()} "
                  f"render={runtime_guard.is_render()}")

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
            """Clean/typeset karke page turant done karo (status per page).
            Done save synchronous hai — page taiyaar hote hi progress
            turant update hota hai."""
            set_page(page_no, status="processing", stage="typeset")
            try:
                final = _finish_page(snapshot, page_no, original, regions,
                                     settings, pacer=pacer,
                                     on_pause=note_pause)
            except Exception as exc:
                set_page(page_no, status="failed", stage=None,
                         error=f"Page process nahi hua: {exc}")
                log_warn(f"page failed project={project_id} "
                         f"page={page_no} stage=finish error={exc}")
                return
            set_page(page_no, status="done", stage=None, regions=final,
                     error=None, cached=bool(cached),
                     from_cache=bool(cached), cache_hit=bool(cached))
            log_stage(f"page done project={project_id} page={page_no} "
                      f"cached={bool(cached)} regions={len(final or [])}")
            # Agle batch ke context/history ke liye snapshot bhi taaza rakho
            with snapshot_lock:
                for p in snapshot.get("pages", []):
                    if p["page"] == page_no:
                        p["regions"] = final
                        p["status"] = "done"
            try:
                storage.sync_page_files(project_id, page_no)
            except Exception as exc:
                # state save ho gaya; file sync agli baar ho jayega
                log_warn(f"page file sync fail project={project_id} "
                         f"page={page_no} error={exc}")

        pdir = storage.project_dir(project_id)
        with ThreadPoolExecutor(max_workers=_concurrency(),
                                thread_name_prefix="mangasub-finish") as pool:
            futures = []
            for chunk in chunks:
                if stop.is_set() or _cancelled(project_id):
                    log_stage(f"job batch band (pause/cancel) "
                              f"project={project_id}")
                    break
                chunk_started = time.monotonic()
                log_stage(f"batch start project={project_id} pages={chunk}")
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
                        log_warn(f"page failed project={project_id} "
                                 f"page={page_no} stage=render error={exc}")
                if not rendered:
                    continue
                result = manga_ocr.ocr_pages_batch(
                    snapshot, rendered, settings, pacer=pacer,
                    use_cache=not force)
                elapsed = time.monotonic() - chunk_started
                log_stage(f"batch ocr end project={project_id} "
                          f"pages={[n for n, _ in rendered]} "
                          f"elapsed_s={round(elapsed, 1)} "
                          f"pause={bool(result['pause_error'])}")
                for page_no, original in rendered:
                    if page_no in result["regions"]:
                        futures.append(pool.submit(
                            finish_work, page_no, original,
                            result["regions"][page_no],
                            result["cached"].get(page_no, False)))
                    elif page_no in result["errors"]:
                        set_page(page_no, status="failed", stage=None,
                                 error=result["errors"][page_no])
                        log_warn(f"page failed project={project_id} "
                                 f"page={page_no} stage=ocr "
                                 f"error={result['errors'][page_no]}")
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
                if elapsed > BATCH_DEADLINE_S:
                    # Batch 5 minute se zyada atka: ho gaye page finish
                    # honge, aage ke batch pause — saaf error ke saath.
                    note_pause(
                        "Ek page-batch 5 minute se zyada atka raha, isliye "
                        "job pause kar diya hai. Ho gaye page save hain; "
                        "Process dabakar resume karo.")
                    log_warn(f"batch deadline paar project={project_id} "
                             f"elapsed_s={round(elapsed, 1)}")
                    break
            for fut in as_completed(futures):
                try:
                    fut.result()  # finish_work apna error page par likhta hai
                except Exception as exc:
                    log_warn(f"finish future fail project={project_id} "
                             f"error={exc}")

        final_status = []

        def finish(proj):
            # jo page shuru hi nahi hue wo pending rahein (resume ke liye)
            for p in proj["pages"]:
                if p["status"] == "processing":
                    p["status"] = "pending"
                    p["stage"] = None
            if _cancelled(project_id):
                proj["status"] = "cancelled"
            elif pause_error:
                proj["status"] = "paused"
                proj["error"] = pause_error[0]
            else:
                statuses = [p["status"] for p in proj["pages"]]
                if all(s == "done" for s in statuses):
                    proj["status"] = "completed"
                    proj["error"] = None
                    proj["auto_resume_count"] = 0
                elif any(s == "failed" for s in statuses) and not any(
                        s in ("pending", "processing") for s in statuses):
                    proj["status"] = "failed"
                    proj["error"] = "Kuch pages fail hue — page par error dekho aur reprocess karo."
                else:
                    proj["status"] = "paused"
            final_status.append(proj["status"])
        _update(project_id, finish)
        log_stage(f"job end project={project_id} "
                  f"status={final_status[0] if final_status else '?'} "
                  f"elapsed_s={round(time.monotonic() - started, 1)}")
    except Exception as exc:
        # Thread yahan mare to status "processing" hi chhodo — watchdog
        # 2 minute ke andar resume karega (cap ke saath). Saaf log rakho.
        log_warn(f"job crash project={project_id} error={exc} — "
                 f"status processing chhoda, watchdog resume karega")
    finally:
        heartbeat_stop.set()
        with _registry_lock:
            _cancel.discard(project_id)
