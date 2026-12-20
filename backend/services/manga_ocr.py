"""OCR orchestration: cache, glossary, multi-page Gemini, RapidOCR overlap.

- Page cache: image hash + model + style par taiyaar regions; hit par
  Gemini call bilkul nahi hoti.
- Glossary project ke saath storage me (Supabase kv / local); prompt me
  sirf wahi entry jaati hai jo page ke text (RapidOCR/context) me aayi ho.
- RapidOCR line-detect Gemini call ke saath thread me overlap hota hai.
- Manhwa lambe strip tile (overlap ke saath) me OCR, duplicate hata kar.
- 429 par QuotaError upar jaata hai — job pause, key auto-shift kabhi nahi.
"""
from __future__ import annotations

import hashlib
import re
import threading
from concurrent.futures import ThreadPoolExecutor, wait as futures_wait
from pathlib import Path

from PIL import Image

from models.schemas import normalize_region
from services import (ocr_boxes, panel_safe, pdf_processor, runtime_guard,
                      storage, translator)
from services.runtime_guard import log_stage, log_warn
from services.translator import ConfigError, GeminiError, QuotaError


def _ocr_workers(page_count: int) -> int:
    """RapidOCR worker: Render (512MB) par 1 (serial) — 3 parallel page
    image + engine RAM bhar dete the. Laptop par 3 tak overlap."""
    if runtime_guard.is_render():
        return 1
    return min(3, max(1, page_count))

CONTEXT_BUDGET_CHARS = 1600  # ~400 token; history+summary isse zyada nahi


def require_active_key_model():
    """(api_key, model) or raise ConfigError with a clean message. No fakes."""
    slot, api_key, model = storage.get_active_key_and_model()
    if not api_key:
        raise ConfigError(
            "Koi API key active nahi hai. Pehle API Settings me Gemini key daalo "
            "aur use active karo, fir process karo.")
    if not model:
        raise ConfigError(
            "Pehle API Settings me model chuno (key test karke model select karo), "
            "fir process karo.")
    return api_key, model


def active_model() -> str:
    """Cache pehchan ke liye model, key ho ya na ho."""
    _, _, model = storage.get_active_key_and_model()
    return model or ""


def batch_size(settings: dict) -> int:
    return translator.pages_per_call_for_model(active_model(), settings)


def make_pacer(settings: dict) -> translator.RatePacer:
    return translator.RatePacer(active_model(), settings)


# ------------------------------------------------------------- context
def _page_dialogue_lines(page: dict) -> list:
    lines = []
    for r in sorted(page.get("regions", []),
                    key=lambda r: (r.get("reading_order", 0),
                                   (r.get("bbox") or [0, 0])[1])):
        if r.get("original_text") and not r.get("preserve_original"):
            lines.append(f"{r['original_text']} -> {r.get('translation', '')}")
    return lines


def _page_summary(page: dict, budget: int) -> str:
    """Chhota extractive summary (extra Gemini call nahi, token bachta hai)."""
    texts = [r.get("translation") or r.get("original_text") or ""
             for r in sorted(page.get("regions", []),
                             key=lambda r: r.get("reading_order", 0))
             if not r.get("preserve_original")]
    summary = " ".join(t.strip() for t in texts if t.strip())
    if len(summary) > budget:
        summary = summary[:budget].rsplit(" ", 1)[0] + "…"
    return summary


def previous_context(project: dict, page_no: int,
                     budget_chars: int = CONTEXT_BUDGET_CHARS) -> str:
    """Translation history: pichhle 3 page — taaza page poora dialogue
    reading-order me, usse purane sirf chhota summary. Kul budget pakka."""
    done = [p for p in project.get("pages", [])
            if p["page"] < page_no and p.get("regions")]
    if not done:
        return ""
    done.sort(key=lambda p: p["page"])
    parts = []
    older = done[-3:-1]
    for page in older:
        summary = _page_summary(page, 240)
        if summary:
            parts.append(f"Page {page['page']} summary: {summary}")
    latest = done[-1]
    lines = _page_dialogue_lines(latest)
    if lines:
        parts.append(f"Page {latest['page']} dialogue (reading order):\n"
                     + "\n".join(lines))
    text = "\n".join(parts)
    if len(text) > budget_chars:
        # Summary pehle katao, taaza dialogue aakhir me bache
        text = text[-budget_chars:]
        text = text[text.find("\n") + 1:] if "\n" in text else text
    return text


# ------------------------------------------------------------- glossary
def stored_glossary(project: dict) -> list:
    try:
        return storage.get_glossary(project.get("id", ""))
    except Exception:
        return []


def auto_glossary_entries(project: dict, page_no: int) -> list:
    """Pichhle page ke chhote original->translation jode (stored ke alawa)."""
    seen = {}
    for page in project.get("pages", []):
        if page["page"] < page_no:
            for r in page.get("regions", []):
                orig = (r.get("original_text") or "").strip()
                trans = (r.get("translation") or "").strip()
                if orig and trans and len(orig) <= 40 and orig not in seen:
                    seen[orig] = trans
    return [{"source": k, "target": v, "translation": v}
            for k, v in list(seen.items())[:50]]


def all_glossary_entries(project: dict, page_no: int) -> list:
    """Stored (user wala) pehle, fir auto; duplicate source ek hi baar."""
    entries, seen = [], set()
    for entry in stored_glossary(project) + auto_glossary_entries(project, page_no):
        key = entry["source"].lower()
        if key not in seen:
            seen.add(key)
            entries.append(entry)
    return entries


def filter_glossary_entries(entries: list, page_text: str) -> list:
    """Sirf wahi entry jo page ke text me aayi ho — token bachta hai.

    Page text pata na ho (RapidOCR band/fail) to saari entry bhejo,
    naam galat hone se token bachana zyada mehenga padega.
    """
    text = (page_text or "").lower()
    if not text.strip():
        return list(entries)
    kept = []
    for entry in entries:
        source = entry["source"].lower()
        if source in text:
            kept.append(entry)
            continue
        tokens = [t for t in re.findall(r"[a-z0-9']+", source) if len(t) >= 3]
        if tokens and any(t in text for t in tokens):
            kept.append(entry)
    return kept


def glossary(project: dict, page_no: int, page_text: str = "") -> str:
    entries = filter_glossary_entries(
        all_glossary_entries(project, page_no), page_text)
    return storage.glossary_text(entries)


_NAME_RE = re.compile(r"^[A-Z][A-Za-z'’.-]*(?:\s+[A-Z][A-Za-z'’.-]*){0,2}$")


def extract_glossary_candidates(regions: list) -> list:
    """Gemini jawab se naye naam khud pakdo (auto glossary extraction).

    Sirf pakke naam jaise chhote original (Capitalized 1-3 shabd) —
    aam dialogue glossary me nahi ghusega. User ki entry kabhi overwrite
    nahi hoti (merge_glossary purana rakhta hai).
    """
    candidates = []
    for r in regions or []:
        orig = (r.get("original_text") or "").strip()
        trans = (r.get("translation") or "").strip()
        if not orig or not trans or r.get("preserve_original"):
            continue
        if len(orig) <= 40 and _NAME_RE.match(orig):
            candidates.append({"source": orig, "target": trans,
                               "translation": trans})
    return candidates


def learn_glossary(project_id: str, regions: list) -> None:
    candidates = extract_glossary_candidates(regions)
    if not candidates or not project_id:
        return
    try:
        storage.merge_glossary(project_id, candidates)
    except Exception:
        pass  # glossary save fail ho to page ka kaam na ruke


def learn_glossary_from_edit(project_id: str, old_regions: list,
                             new_regions: list) -> None:
    """Region edit me naam/translation badle to glossary pakka update."""
    old_by_id = {r.get("id"): r for r in old_regions or []}
    for r in new_regions or []:
        old = old_by_id.get(r.get("id")) or {}
        orig = (r.get("original_text") or "").strip()
        trans = (r.get("translation") or "").strip()
        if not orig or not trans or len(orig) > 60:
            continue
        if (orig != (old.get("original_text") or "").strip()
                or trans != (old.get("translation") or "").strip()):
            try:
                storage.update_glossary_entry(project_id, orig, trans)
            except Exception:
                pass


# ------------------------------------------------------------- page cache
def image_sha256(image_path: Path) -> str:
    digest = hashlib.sha256()
    with open(image_path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def cache_key_for(image_path: Path, model: str, settings: dict) -> str:
    # Pehchan: image hash + model + style (SFX mode bhi, warna SFX setting
    # badalne par purani translation chipak jayegi)
    style = settings.get("style", "Natural")
    sfx = "translate" if settings.get("translate_sfx") else "preserve"
    return storage.page_cache_key(image_sha256(image_path), model,
                                  f"{style}|sfx:{sfx}")


def _cached_regions(image_path: Path, model: str, settings: dict):
    if not model:
        return None
    try:
        regions = storage.get_page_cache(cache_key_for(image_path, model, settings))
    except Exception:
        return None
    if regions is None:
        return None
    # Font/alignment/SFX setting aaj wali lage, box/translation cache wala
    regions = [normalize_region(r, i, settings) for i, r in enumerate(regions)]
    return _sort_reading_order(regions)


def _save_cache(image_path: Path, model: str, settings: dict, regions: list) -> None:
    if not model:
        return
    try:
        storage.set_page_cache(cache_key_for(image_path, model, settings),
                               regions, model=model,
                               style=settings.get("style", "Natural"))
    except Exception:
        pass  # cache fail ho to page fail nahi hoga


# ------------------------------------------------------------- finalize
def _sort_reading_order(regions: list, manhwa: bool = False) -> list:
    """Dialogue reading-order me sort karke 1..n number pakka karo."""
    if manhwa:
        regions.sort(key=lambda r: ((r.get("bbox") or [0, 0])[1],
                                    (r.get("bbox") or [0, 0])[0]))
    else:
        regions.sort(key=lambda r: (r.get("reading_order") or 999,
                                    (r.get("bbox") or [0, 0])[1],
                                    -(r.get("bbox") or [0, 0])[0]))
    for i, r in enumerate(regions):
        r["reading_order"] = i + 1
        if not r.get("id"):
            r["id"] = f"r{i + 1}"
    return regions


def _finalize_regions(raw_regions: list, image_path: Path, settings: dict,
                      ocr_lines=None, manhwa: bool = False) -> list:
    regions = [normalize_region(r, i, settings)
               for i, r in enumerate(raw_regions or [])]
    if manhwa:
        # Lambe strip par RapidOCR/panel contour bhaari aur galat ho sakta
        # hai; Gemini bubble hi rakho, safai bubble ke andar hi hogi.
        for r in regions:
            if not r.get("preserve_original") and r.get("safe_clean") is None:
                r["safe_clean"] = True
    else:
        if ocr_lines is None:
            ocr_lines = ocr_boxes.detect_lines(Path(image_path), settings)
        regions = ocr_boxes.match_regions(regions, ocr_lines)
        regions = panel_safe.refine_regions(Path(image_path), regions, settings)
        regions = [normalize_region(r, i, settings)
                   for i, r in enumerate(regions)]
    return _sort_reading_order(regions, manhwa=manhwa)


# ------------------------------------------------------------- manhwa tiles
def map_tile_region(region: dict, tile_y0: int, tile_h: int,
                    page_h: int) -> dict:
    """Tile ke 0-1000 coordinate ko poore strip ke 0-1000 par map karo."""
    region = dict(region)

    def map_y(y):
        return round((tile_y0 + float(y) / 1000.0 * tile_h) / page_h * 1000, 2)

    for field in ("bbox", "bubble_bbox"):
        box = region.get(field)
        if box and len(box) == 4:
            region[field] = [box[0], map_y(box[1]), box[2], map_y(box[3])]
    if region.get("polygon"):
        region["polygon"] = [[pt[0], map_y(pt[1])] for pt in region["polygon"]
                             if len(pt) >= 2]
    if region.get("line_height"):
        region["line_height"] = round(
            float(region["line_height"]) * tile_h / page_h, 3)
    return region


def _iou(a, b) -> float:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    if x2 <= x1 or y2 <= y1:
        return 0.0
    inter = (x2 - x1) * (y2 - y1)
    area_a = max(1.0, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1.0, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / (area_a + area_b - inter)


def _same_text(a: str, b: str) -> bool:
    norm = lambda t: set(re.findall(r"[a-z0-9']+", (t or "").lower()))
    ta, tb = norm(a), norm(b)
    if not ta or not tb:
        return (a or "").strip().lower() == (b or "").strip().lower()
    return len(ta & tb) / max(len(ta), len(tb)) >= 0.6


def dedupe_regions(regions: list) -> list:
    """Overlap tile se aaye duplicate hatao (IoU ya center paas + text mel)."""
    kept = []
    for region in regions or []:
        box = region.get("bbox") or [0, 0, 0, 0]
        center = ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)
        duplicate_at = None
        for i, other in enumerate(kept):
            obox = other.get("bbox") or [0, 0, 0, 0]
            ocenter = ((obox[0] + obox[2]) / 2.0, (obox[1] + obox[3]) / 2.0)
            center_close = (abs(center[0] - ocenter[0]) <= 30
                            and abs(center[1] - ocenter[1]) <= 15)
            if _iou(box, obox) >= 0.5 or (
                    center_close and _same_text(region.get("original_text"),
                                                other.get("original_text"))):
                duplicate_at = i
                break
        if duplicate_at is None:
            kept.append(region)
        else:
            # Zyada pakka (confidence zyada / text lamba) wala rakho
            other = kept[duplicate_at]
            score = lambda r: ((r.get("confidence") or 0),
                               len(r.get("original_text") or ""))
            if score(region) > score(other):
                kept[duplicate_at] = region
    return kept


def _ocr_manhwa_page(project: dict, page_no: int, image_path: Path,
                     settings: dict, api_key: str, model: str,
                     pacer, glossary_entries: list) -> list:
    with Image.open(image_path) as img:
        width, height = img.size
        ranges = pdf_processor.tile_ranges(height)
        entries = []
        for i, (y0, y1) in enumerate(ranges):
            tile = img.crop((0, y0, width, y1)).copy()
            entries.append({
                "key": i, "page_no": i + 1,
                "label": f"PAGE {page_no} PART {i + 1}/{len(ranges)}",
                "image": tile,
                # Context sirf pehle tile par (token duplicate na ho);
                # glossary saajhi ek baar jaati hai
                "previous_context": (previous_context(project, page_no)
                                     if i == 0 else ""),
                # Tile ki likhai chhoti na ho: tile height tak image bhejo
                "max_px": max(1500, min(2000, y1 - y0)),
                "_y0": y0, "_y1": y1,
            })
    size = translator.pages_per_call_for_model(model, settings)
    raw_all = []
    for start in range(0, len(entries), size):
        chunk = entries[start:start + size]
        # page_no = PART number hi rakho, taaki jawab ka page label se mile
        results, errors = translator.ocr_translate_pages(
            chunk, api_key, model, settings,
            glossary=storage.glossary_text(glossary_entries), pacer=pacer)
        if errors and not results:
            raise next(iter(errors.values()))
        for entry in chunk:
            for region in results.get(entry["key"], []):
                raw_all.append(map_tile_region(
                    region, entry["_y0"], entry["_y1"] - entry["_y0"], height))
    raw_all = dedupe_regions(
        [normalize_region(r, i, settings) for i, r in enumerate(raw_all)])
    return _finalize_regions(raw_all, image_path, settings, manhwa=True)


# ------------------------------------------------------------- main entry
def ocr_pages_batch(project: dict, pages: list, settings: dict,
                    pacer=None, use_cache: bool = True) -> dict:
    """Kai page ek saath. pages: [(page_no, image_path), ...]

    Returns {"regions": {page_no: regions}, "cached": {page_no: bool},
             "errors": {page_no: message}, "pause_error": message|None}
    429/config par pause_error aata hai, ho gaye page regions me milte
    hain, baki caller pending rakhega. Key auto-shift kabhi nahi.
    """
    settings = settings or {}
    model = active_model()
    out = {"regions": {}, "cached": {}, "errors": {}, "pause_error": None}
    misses = []
    for page_no, image_path in pages:
        image_path = Path(image_path)
        cached = _cached_regions(image_path, model, settings) if use_cache else None
        if cached is not None:
            out["regions"][page_no] = cached
            out["cached"][page_no] = True
        else:
            misses.append((page_no, image_path))
    if not misses:
        return out
    try:
        api_key, model = require_active_key_model()
    except ConfigError as exc:
        out["pause_error"] = str(exc)
        return out
    pacer = pacer or translator.RatePacer(model, settings)

    # Manhwa strip alag tile raste se; aam page ek multi-page call me
    normal, manhwa = [], []
    for page_no, image_path in misses:
        try:
            with Image.open(image_path) as img:
                long_strip = pdf_processor.is_long_strip(*img.size)
        except Exception:
            long_strip = False
        (manhwa if long_strip else normal).append((page_no, image_path))

    # RapidOCR thread me shuru karo — Gemini wait ke saath overlap chalega
    # (Render par serial 1 worker, RAM guard; engine lock pehle se hai)
    log_stage(f"ocr batch start pages={[n for n, _ in normal]} "
              f"rapidocr_workers={_ocr_workers(len(normal))} "
              f"manhwa={[n for n, _ in manhwa]}")
    ocr_pool = ThreadPoolExecutor(max_workers=_ocr_workers(len(normal)),
                                  thread_name_prefix="mangasub-rapidocr")
    ocr_futures = {page_no: ocr_pool.submit(
        ocr_boxes.detect_lines, image_path, settings)
        for page_no, image_path in normal}
    # Glossary filter ke liye OCR text mile to achha; zyada wait nahi —
    # der ho to saari glossary jayegi aur OCR peeche chalta rahega.
    ocr_lines = {}
    if ocr_futures:
        futures_wait(list(ocr_futures.values()), timeout=0.8)
    for page_no, future in ocr_futures.items():
        if future.done():
            try:
                ocr_lines[page_no] = future.result()
            except Exception:
                ocr_lines[page_no] = []
        else:
            ocr_lines[page_no] = None  # peeche chalta rahega, baad me milega

    try:
        if normal:
            entries = []
            for page_no, image_path in normal:
                lines = ocr_lines.get(page_no)
                page_text = " ".join(l.get("text", "") for l in lines or [])
                context = previous_context(project, page_no)
                entries.append({
                    "key": page_no, "page_no": page_no,
                    "label": f"PAGE {page_no}", "image": image_path,
                    "previous_context": context,
                    "glossary": glossary(project, page_no,
                                         page_text + "\n" + context),
                })
            try:
                results, errors = translator.ocr_translate_pages(
                    entries, api_key, model, settings, pacer=pacer)
            except QuotaError as exc:
                results, errors = exc.partial_results, {}
                out["pause_error"] = str(exc)
            for page_no, exc in errors.items():
                out["errors"][page_no] = str(exc)
            for page_no, image_path in normal:
                if page_no not in results:
                    continue
                lines = ocr_lines.get(page_no)
                if lines is None:
                    try:
                        lines = ocr_futures[page_no].result(timeout=30)
                    except Exception as exc:
                        # OCR timeout/fail par aage badho — Gemini box +
                        # panel_safe se kaam chalega, page nahi atkega.
                        log_warn(f"rapidocr timeout/fail page={page_no} "
                                 f"error={type(exc).__name__} — aage badhe")
                        lines = []
                regions = _finalize_regions(
                    results[page_no], image_path, settings, ocr_lines=lines)
                out["regions"][page_no] = regions
                out["cached"][page_no] = False
                _save_cache(image_path, model, settings, regions)
                learn_glossary(project.get("id", ""), regions)
        if manhwa and not out["pause_error"]:
            for page_no, image_path in manhwa:
                try:
                    regions = _ocr_manhwa_page(
                        project, page_no, image_path, settings, api_key,
                        model, pacer,
                        all_glossary_entries(project, page_no))
                except (QuotaError, ConfigError) as exc:
                    out["pause_error"] = str(exc)
                    break
                except GeminiError as exc:
                    out["errors"][page_no] = str(exc)
                    continue
                out["regions"][page_no] = regions
                out["cached"][page_no] = False
                _save_cache(image_path, model, settings, regions)
                learn_glossary(project.get("id", ""), regions)
    finally:
        for future in ocr_futures.values():
            future.cancel()
        ocr_pool.shutdown(wait=False)
    return out


def ocr_page(project: dict, page_no: int, image_path: Path, settings: dict,
             pacer=None, use_cache: bool = True) -> list:
    """Return normalized regions for one page (cache hit par call nahi)."""
    result = ocr_pages_batch(project, [(page_no, Path(image_path))], settings,
                             pacer=pacer, use_cache=use_cache)
    if page_no in result["regions"]:
        return result["regions"][page_no]
    if result["pause_error"]:
        # Quota hai ya config, message se pehchano taaki caller pause kare
        if "429" in result["pause_error"] or "limit" in result["pause_error"]:
            raise QuotaError(result["pause_error"])
        raise ConfigError(result["pause_error"])
    raise GeminiError(result["errors"].get(
        page_no, "Page OCR nahi hua. Dobara process karo."))
