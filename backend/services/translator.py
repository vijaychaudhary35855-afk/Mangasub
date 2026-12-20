"""Gemini API calls: page OCR+translation prompt and text retranslation.

No fake results: missing key/model or API failure raises a clean error.
429 (quota) raises QuotaError — caller pauses the job; we never auto-switch
to another key. Active key changes are manual only.
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import threading
import time
from pathlib import Path

import httpx
from PIL import Image

try:
    from services.runtime_guard import log_stage, log_warn
except ImportError:  # seedha module ke roop me chale to
    from runtime_guard import log_stage, log_warn  # type: ignore

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"

# Ek Gemini call zyada se zyada 90s; retry milakar ek batch-call 5
# minute se zyada nahi atkega — uske baad saaf timeout error.
GEMINI_TIMEOUT_S = 90.0
GEMINI_DEADLINE_S = 300.0


def _gemini_timeout_s() -> float:
    try:
        return max(5.0, float(os.environ.get(
            "MANGASUB_GEMINI_TIMEOUT_S", str(GEMINI_TIMEOUT_S))))
    except Exception:
        return GEMINI_TIMEOUT_S


def _gemini_deadline_s() -> float:
    try:
        return max(10.0, float(os.environ.get(
            "MANGASUB_GEMINI_DEADLINE_S", str(GEMINI_DEADLINE_S))))
    except Exception:
        return GEMINI_DEADLINE_S


def _client_kwargs() -> dict:
    """httpx kwargs honouring proxy + custom CA env vars.

    Some environments set a proxy URL whose userinfo contains unescaped
    characters that httpx rejects, and a custom CA bundle in SSL_CERT_FILE
    that certifi would ignore. Sanitise the proxy userinfo and use the
    system CA bundle when provided.
    """
    from urllib.parse import quote

    kwargs = {}
    cert = os.environ.get("SSL_CERT_FILE")
    if cert and os.path.exists(cert):
        kwargs["verify"] = cert
    proxy = (os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
             or os.environ.get("all_proxy") or os.environ.get("ALL_PROXY"))
    if proxy and "://" in proxy:
        scheme, rest = proxy.split("://", 1)
        if "@" in rest:
            userinfo, hostport = rest.rsplit("@", 1)
            user, sep, password = userinfo.partition(":")
            if sep:
                userinfo = f"{quote(user, safe='')}:{quote(password, safe='')}"
            else:
                userinfo = quote(user, safe="")
            proxy = f"{scheme}://{userinfo}@{hostport}"
        kwargs["proxy"] = proxy
        kwargs["trust_env"] = False
    return kwargs

STYLE_GUIDE = {
    "Natural": "natural, roz-marra ki Hinglish (Roman Hindi mixed with common English words)",
    "Simple": "bahut simple aur saaf Hinglish, chhote sentences",
    "Casual": "casual doston wali Hinglish, thoda slang chalega",
    "Anime": "anime fan-sub style Hinglish, expressive, honorifics (senpai, sensei) waise hi rakho",
}

QUOTA_MESSAGE = ("API limit khatam ho gayi (429 quota). Job pause kar diya hai — "
                 "API Settings me dusri key active karke resume karo.")


class GeminiError(Exception):
    """Clean, user-facing error."""


class QuotaError(GeminiError):
    """429 quota. partial_results me us batch ke ho gaye page mil sakte
    hain (multi-page me kuch page aa gaye, retry par limit lagi) — caller
    unhe bacha le, baki pause. Key auto-shift kabhi nahi hota."""

    def __init__(self, message=QUOTA_MESSAGE, partial_results=None):
        super().__init__(message)
        self.partial_results = partial_results or {}


class ConfigError(GeminiError):
    """Missing key/model — job should pause, not fail every page."""
    pass


def _retry_base() -> float:
    try:
        return float(os.environ.get("MANGASUB_RETRY_BASE", "1.0"))
    except Exception:
        return 1.0


# ------------------------------------------------------------ rate pacing
def _model_kind(model: str) -> str:
    n = (model or "").lower().replace("models/", "")
    if "flash-lite" in n or n.endswith("-lite"):
        return "lite"
    if "hydrogen" in n:
        return "hydrogen"
    if "flash" in n:
        return "flash"
    return "other"


def pacing_gap_seconds(model: str, settings: dict = None) -> float:
    """Call shuru hone ke beech ka kam-se-kam gap (free RPM ke hisaab se).

    Lite ~4.5s, Flash/Hydrogen ~12s. Setting rate_pacing off ho to 0.
    Default on hai taaki user ko kuch set na karna pade.
    """
    if settings is not None and not settings.get("rate_pacing", True):
        return 0.0
    if os.environ.get("MANGASUB_RATE_PACING", "1") == "0":
        return 0.0
    kind = _model_kind(model)
    if kind == "lite":
        return 4.5
    if kind in ("flash", "hydrogen"):
        return 12.0
    return 6.0


def pages_per_call_for_model(model: str, settings: dict = None) -> int:
    """Ek Gemini call me kitne page. Setting 0 = auto (default).

    Auto: Lite 2 page/call (tez, zyada page), Flash/Hydrogen 4 page/call.
    User ne setting me ginti di ho to wahi (1-6 clamp).
    """
    try:
        chosen = int((settings or {}).get("pages_per_call", 0) or 0)
    except Exception:
        chosen = 0
    if chosen > 0:
        return max(1, min(6, chosen))
    kind = _model_kind(model)
    if kind == "lite":
        return 2
    if kind in ("flash", "hydrogen"):
        return 4
    return 1


class RatePacer:
    """Thread-safe pacing: har call ka start pichhle start se gap par.

    Pehli call turant jaati hai. Call khud lambi chale to agli call ko
    extra wait nahi (gap start-se-start hai, free RPM waisa hi ginata hai).
    """

    def __init__(self, model: str = "", settings: dict = None,
                 gap: float = None, clock=time.monotonic, sleep=time.sleep):
        self.gap = pacing_gap_seconds(model, settings) if gap is None else float(gap)
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._next_allowed = None

    def wait(self) -> float:
        """Zaroorat ho to ruko. Kitna ruke (second), wo batao."""
        if self.gap <= 0:
            return 0.0
        with self._lock:
            now = self._clock()
            start = now if self._next_allowed is None else max(now, self._next_allowed)
            self._next_allowed = start + self.gap
            delay = start - now
        if delay > 0:
            self._sleep(delay)
        return delay


_shared_pacers = {}
_shared_pacers_lock = threading.Lock()


def _shared_pacer(model: str, settings: dict = None) -> RatePacer:
    """Single callon (retranslate/shorten/single page) ke liye saajha pacer."""
    gap = pacing_gap_seconds(model, settings)
    key = ((model or "").lower(), gap)
    with _shared_pacers_lock:
        pacer = _shared_pacers.get(key)
        if pacer is None:
            pacer = RatePacer(model, settings, gap=gap)
            _shared_pacers[key] = pacer
        return pacer


def reset_pacing() -> None:
    with _shared_pacers_lock:
        _shared_pacers.clear()


def _api_error_message(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        msg = (data.get("error") or {}).get("message") or ""
    except Exception:
        msg = ""
    msg = str(msg).strip()[:300]
    if resp.status_code in (400, 403):
        return f"Gemini ne request mana kar di ({resp.status_code}). Key sahi hai ya nahi check karo." + (f" Detail: {msg}" if msg else "")
    return f"Gemini API error ({resp.status_code})." + (f" Detail: {msg}" if msg else "")


def _post_generate(api_key: str, model: str, payload: dict,
                   settings: dict = None, pacer: RatePacer = None) -> dict:
    # Rate pacing: batch wala pacer mile to wahi, warna saajha pacer.
    # 429 aaye to QuotaError — caller job pause karega, key shift nahi.
    (pacer or _shared_pacer(model, settings)).wait()
    model_name = model.strip()
    if model_name.startswith("models/"):
        model_name = model_name[len("models/"):]
    url = f"{GEMINI_BASE}/models/{model_name}:generateContent"
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    last_exc = None
    deadline = time.monotonic() + _gemini_deadline_s()
    for attempt in range(3):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            log_warn(f"gemini deadline paar model={model_name} "
                     f"attempt={attempt + 1}")
            raise GeminiError(
                "Gemini call 5 minute se zyada atki rahi, isliye rok di. "
                "Ho gaye page save hain; Process dabakar resume karo.")
        timeout = min(_gemini_timeout_s(), remaining)
        call_started = time.monotonic()
        log_stage(f"gemini call start model={model_name} "
                  f"attempt={attempt + 1} timeout_s={round(timeout)}")
        try:
            with httpx.Client(timeout=timeout, **_client_kwargs()) as client:
                resp = client.post(url, headers=headers, json=payload)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            last_exc = exc
            log_warn(f"gemini call fail model={model_name} "
                     f"attempt={attempt + 1} "
                     f"elapsed_s={round(time.monotonic() - call_started, 1)} "
                     f"error={type(exc).__name__}")
            if attempt < 2 and time.monotonic() < deadline:
                time.sleep(min(_retry_base() * (2 ** attempt),
                               max(0.0, deadline - time.monotonic())))
                continue
            raise GeminiError("Network error — Gemini tak pahunch nahi paya. Internet check karke dobara try karo.")
        log_stage(f"gemini call end model={model_name} "
                  f"attempt={attempt + 1} status={resp.status_code} "
                  f"elapsed_s={round(time.monotonic() - call_started, 1)}")
        if resp.status_code == 429:
            raise QuotaError(QUOTA_MESSAGE)
        if resp.status_code >= 500:
            if attempt < 2 and time.monotonic() < deadline:
                time.sleep(min(_retry_base() * (2 ** attempt),
                               max(0.0, deadline - time.monotonic())))
                continue
            raise GeminiError(_api_error_message(resp))
        if resp.status_code != 200:
            raise GeminiError(_api_error_message(resp))
        try:
            return resp.json()
        except Exception:
            raise GeminiError("Gemini ka jawab samajh nahi aaya (invalid JSON).")
    raise GeminiError(f"Gemini call fail ho gayi: {last_exc}")


def _extract_text(data: dict) -> str:
    try:
        parts = data["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts).strip()
    except Exception:
        # blocked / empty candidate
        feedback = data.get("promptFeedback") or {}
        reason = feedback.get("blockReason")
        if reason:
            raise GeminiError(f"Gemini ne page block kar diya ({reason}). Ye page manual check karo.")
        raise GeminiError("Gemini ne khaali jawab diya. Dobara try karo.")


def _page_instructions(settings: dict) -> str:
    style = STYLE_GUIDE.get(settings.get("style", "Natural"), STYLE_GUIDE["Natural"])
    translate_sfx = bool(settings.get("translate_sfx", False))
    preserve_sfx = settings.get("preserve_sfx", True) and not translate_sfx
    return f"""Task:
1. Detect every ENGLISH text region on the page (dialogue bubbles, thought bubbles, narration boxes, signs). Ignore Japanese text.
2. For each region give its bounding box in normalized 0-1000 coordinates for the whole page: [x1, y1, x2, y2] where (0,0) is top-left and (1000,1000) is bottom-right. bbox should tightly cover the text itself. bubble_bbox should cover the whole speech bubble / box interior where translated text can be placed (same or larger than bbox).
3. Transcribe the English text exactly in original_text.
4. Translate it to Hinglish written in Roman script only (never Devanagari). Style: {style}. Keep character names as-is. Keep the emotion and length roughly similar to the original.
5. ENGLISH sound effects (SFX like BOOM, BAM, CRASH): region_type "sfx", preserve_original {"true" if preserve_sfx else "false"}, translation = {"original_text" if preserve_sfx else "Hinglish SFX (BOOM -> DHADAM, BAM -> DHAM, CRASH -> TADAK), utna hi chhota"}. Japanese text/SFX/signs ko bilkul haath mat lagao — unhe region me shamil hi mat karo.
6. region_type is one of: dialogue, thought, narration, sfx, sign, other.
7. reading_order: manga reading order (right-to-left, top-to-bottom), starting at 1. For a long vertical strip part, top-to-bottom.
8. confidence: 0.0-1.0, how sure you are about the transcription and box.
9. bold/italic: true if the original lettering looks bold/italic (shouting = bold)."""


_REGION_SHAPE = ('{"original_text": "...", "translation": "...", '
                 '"region_type": "dialogue", "bbox": [x1,y1,x2,y2], '
                 '"bubble_bbox": [x1,y1,x2,y2], "reading_order": 1, '
                 '"confidence": 0.95, "preserve_original": false, '
                 '"bold": false, "italic": false}')


def _glossary_block(glossary: str) -> str:
    if not glossary:
        return ""
    return ("\n\nGlossary — ye naam/shabd har page par bilkul aise hi rakho, "
            f"badlo mat:\n{glossary[:3000]}")


def build_page_prompt(settings: dict, previous_context: str = "", glossary: str = "") -> str:
    prompt = ("You are a manga OCR + translation engine. "
              "Look at this manga page image.\n\n"
              + _page_instructions(settings)
              + "\n\nReturn ONLY JSON in exactly this shape:\n"
              + '{"regions": [' + _REGION_SHAPE + "]}\n"
              + 'If there is no English text, return {"regions": []}.')
    if previous_context:
        prompt += f"\n\nPrevious page dialogue (for context, do not re-translate):\n{previous_context[:2000]}"
    prompt += _glossary_block(glossary)
    return prompt


def build_multi_page_prompt(settings: dict, entries: list, glossary: str = "") -> str:
    """entries: [{key, label, previous_context}] — har image se pehle label."""
    labels = ", ".join(str(e["label"]) for e in entries)
    prompt = ("You are a manga OCR + translation engine. "
              f"Neeche {len(entries)} manga page image hain, har image se pehle "
              f"uska label hai ({labels}). Har page ko alag-alag padho, "
              "ek page ka text dusre page me mat milao. Coordinates har page "
              "ke apne 0-1000 hisaab se do.\n\n"
              + _page_instructions(settings)
              + "\n\nReturn ONLY JSON in exactly this shape, har page ke liye "
              "ek entry, page number label wala hi rakho "
              "(label PAGE 3 ho to page 3, PART 5 ho to page 5):\n"
              + '{"pages": [{"page": <page number>, "regions": ['
              + _REGION_SHAPE + "]}]}\n"
              + 'Jis page par English text na ho, uske liye "regions": [] do, '
              "page entry gayab mat karo.")
    for e in entries:
        ctx = (e.get("previous_context") or "").strip()
        if ctx:
            prompt += (f"\n\n{e['label']} se pehle wala dialogue "
                       f"(context ke liye, dobara translate mat karo):\n{ctx[:1600]}")
    # Glossary page-wise filtered aayi ho to har page ki alag; warna saajhi
    per_entry = [(e["label"], e["glossary"]) for e in entries if e.get("glossary")]
    if per_entry:
        for label, text in per_entry:
            prompt += (f"\n\n{label} glossary — ye naam/shabd bilkul aise hi "
                       f"rakho:\n{text[:3000]}")
    else:
        prompt += _glossary_block(glossary)
    return prompt


def image_params(settings: dict = None):
    """Gemini image size/quality. Default 1280px / quality 80 (best).

    gemini_image_px 1024 se neeche clamp nahi hota — usse neeche chhota
    text miss hone lagta hai.
    """
    settings = settings or {}
    try:
        px = int(settings.get("gemini_image_px", 1280) or 1280)
    except Exception:
        px = 1280
    try:
        quality = int(settings.get("jpeg_quality", 80) or 80)
    except Exception:
        quality = 80
    return max(1024, min(2048, px)), max(50, min(95, quality))


def _gemini_image_b64(image, max_px: int = 1280, quality: int = 80) -> str:
    """Gemini ko halki JPEG bhejo: default max 1280px, quality 80.

    image Path bhi ho sakta hai aur PIL Image bhi (manhwa tile crop).
    Coordinates 0-1000 normalized hain, isliye chhoti image se bubble ki
    jagah nahi badalti.
    """
    max_px = max(1024, min(2048, int(max_px or 1280)))
    quality = max(50, min(95, int(quality or 80)))
    if isinstance(image, Image.Image):
        img = image.convert("RGB")
        close = False
    else:
        img = Image.open(Path(image)).convert("RGB")
        close = True
    try:
        if max(img.size) > max_px:
            img.thumbnail((max_px, max_px), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=quality)
        return base64.b64encode(buf.getvalue()).decode("ascii")
    finally:
        if close:
            img.close()


def _parse_json_text(text: str):
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
        text = text.strip()
    return json.loads(text)


def _regions_from_parsed(parsed):
    if isinstance(parsed, dict):
        regions = parsed.get("regions")
    elif isinstance(parsed, list):
        regions = parsed
    else:
        regions = None
    return regions if isinstance(regions, list) else None


def _parse_multi_pages(text: str, entries: list) -> dict:
    """Multi-page jawab ko {key: regions} me todo.

    Kai roop chalenge: {"pages":[{page,regions}]}, {"pages":{"1":[...]}},
    {"1":[...]}, [{page,regions}], {"regions":[{...,page}]}.
    Jo page jawab me nahi hai wo dict me nahi aayega — caller sirf usi
    page ko single call se retry karega.
    """
    parsed = _parse_json_text(text)
    by_page_no = {}
    for e in entries:
        by_page_no.setdefault(e.get("page_no", e["key"]), e["key"])
        by_page_no.setdefault(str(e.get("page_no", e["key"])), e["key"])

    def put(page_ref, regions):
        key = by_page_no.get(page_ref, by_page_no.get(str(page_ref)))
        if key is not None and isinstance(regions, list):
            out[key] = regions

    out = {}
    pages = parsed.get("pages") if isinstance(parsed, dict) else parsed
    if isinstance(pages, list):
        for item in pages:
            if isinstance(item, dict):
                put(item.get("page", item.get("page_no")),
                    item.get("regions"))
    elif isinstance(pages, dict):
        for page_ref, value in pages.items():
            put(page_ref, value.get("regions") if isinstance(value, dict) else value)
    if not out and isinstance(parsed, dict):
        # {"1": [...], "2": [...]} ya regions par page nishaan
        for page_ref, value in parsed.items():
            if page_ref in ("regions",):
                continue
            put(page_ref, value.get("regions") if isinstance(value, dict) else value)
        if not out and isinstance(parsed.get("regions"), list):
            grouped = {}
            for region in parsed["regions"]:
                if isinstance(region, dict) and region.get("page") is not None:
                    grouped.setdefault(region["page"], []).append(region)
            for page_ref, regions in grouped.items():
                put(page_ref, regions)
    return out


def _single_call(entry: dict, api_key: str, model: str, settings: dict,
                 glossary: str, pacer) -> list:
    px, quality = image_params(settings)
    if entry.get("max_px"):
        px = max(px, min(2048, int(entry["max_px"])))
    payload = {
        "contents": [{
            "parts": [
                {"text": build_page_prompt(
                    settings, entry.get("previous_context", ""),
                    entry.get("glossary") or glossary)},
                {"inline_data": {"mime_type": "image/jpeg",
                                 "data": _gemini_image_b64(
                                     entry["image"], px, quality)}},
            ]
        }],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.2,
        },
    }
    data = _post_generate(api_key, model, payload, settings=settings, pacer=pacer)
    try:
        parsed = _parse_json_text(_extract_text(data))
    except GeminiError:
        raise
    except Exception:
        raise GeminiError("Gemini ka JSON jawab parse nahi hua. Page dobara process karo.")
    regions = _regions_from_parsed(parsed)
    if regions is None:
        raise GeminiError("Gemini ke jawab me regions nahi mile. Page dobara process karo.")
    return regions


def ocr_translate_pages(entries: list, api_key: str, model: str,
                        settings: dict, glossary: str = "",
                        pacer: RatePacer = None):
    """Kai page ek Gemini call me. Returns (results, errors).

    entries: [{key, page_no, label, image, previous_context, max_px?}]
    results: {key: raw regions}, errors: {key: GeminiError}
    JSON bigde ya koi page jawab me gayab ho to sirf wahi page single
    call se retry hota hai. 429 par QuotaError uthta hai (partial_results
    me ho gaye page) — key auto-shift bilkul nahi.
    """
    if not entries:
        return {}, {}
    settings = settings or {}
    pacer = pacer or RatePacer(model, settings)
    batch_started = time.monotonic()
    log_stage(f"gemini batch start pages={[e['key'] for e in entries]} "
              f"model={model}")
    if len(entries) == 1:
        try:
            return {entries[0]["key"]: _single_call(
                entries[0], api_key, model, settings, glossary, pacer)}, {}
        except QuotaError:
            raise
        except GeminiError as exc:
            return {}, {entries[0]["key"]: exc}

    px, quality = image_params(settings)
    parts = [{"text": build_multi_page_prompt(settings, entries, glossary)}]
    for entry in entries:
        entry_px = px
        if entry.get("max_px"):
            entry_px = max(px, min(2048, int(entry["max_px"])))
        parts.append({"text": f"{entry['label']} ki image:"})
        parts.append({"inline_data": {
            "mime_type": "image/jpeg",
            "data": _gemini_image_b64(entry["image"], entry_px, quality)}})
    payload = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.2,
        },
    }
    results = {}
    try:
        data = _post_generate(api_key, model, payload,
                              settings=settings, pacer=pacer)
        results = _parse_multi_pages(_extract_text(data), entries)
    except QuotaError:
        raise
    except GeminiError:
        results = {}  # poori multi call bigdi — har page single retry
    except Exception:
        results = {}  # JSON bigda — har page single retry

    errors = {}
    for entry in entries:
        if entry["key"] in results:
            continue
        if time.monotonic() - batch_started > _gemini_deadline_s():
            # Batch kul 5 minute se zyada atka: baki page saaf timeout
            # error ke saath fail, ho gaye page bache rahenge.
            log_warn(f"gemini batch deadline paar page={entry['key']} "
                     f"elapsed_s={round(time.monotonic() - batch_started, 1)}")
            errors[entry["key"]] = GeminiError(
                "Page-batch 5 minute se zyada atka raha, isliye ye page "
                "rok diya. Process dabakar resume karo.")
            continue
        try:
            results[entry["key"]] = _single_call(
                entry, api_key, model, settings, glossary, pacer)
        except QuotaError as exc:
            exc.partial_results = dict(results)
            raise
        except GeminiError as exc:
            errors[entry["key"]] = exc
    log_stage(f"gemini batch end ok={sorted(results)} "
              f"errors={sorted(errors)} "
              f"elapsed_s={round(time.monotonic() - batch_started, 1)}")
    return results, errors


def ocr_translate_page(image_path: Path, api_key: str, model: str, settings: dict,
                       previous_context: str = "", glossary: str = "",
                       pacer: RatePacer = None) -> list:
    """Send page image to Gemini, return raw region dicts."""
    entry = {"key": 1, "page_no": 1, "label": "PAGE 1",
             "image": Path(image_path), "previous_context": previous_context}
    results, errors = ocr_translate_pages(
        [entry], api_key, model, settings, glossary=glossary, pacer=pacer)
    if errors:
        raise errors[1]
    return results[1]


def retranslate_text(original_text: str, api_key: str, model: str, settings: dict,
                     context: str = "", glossary: str = "") -> str:
    style = STYLE_GUIDE.get(settings.get("style", "Natural"), STYLE_GUIDE["Natural"])
    prompt = (
        "Translate this manga dialogue from English to Hinglish in Roman script only "
        f"(never Devanagari). Style: {style}. Keep names as-is. "
        "Reply with ONLY the translation, nothing else.\n"
    )
    if context:
        prompt += f"Context: {context[:1000]}\n"
    if glossary:
        prompt += f"Glossary — ye naam/shabd aise hi rakho:\n{glossary[:2000]}\n"
    prompt += f"Text: {original_text}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.3},
    }
    data = _post_generate(api_key, model, payload, settings=settings)
    text = _extract_text(data).strip().strip('"')
    if not text:
        raise GeminiError("Gemini ne khaali translation diya.")
    return text


def shorten_text(translation: str, api_key: str, model: str, settings: dict,
                 max_chars: int, pacer: RatePacer = None) -> str:
    """Bubble me fit na ho to wahi baat chhote shabdon me (ek hi koshish)."""
    style = STYLE_GUIDE.get(settings.get("style", "Natural"), STYLE_GUIDE["Natural"])
    prompt = (
        "Is Hinglish manga dialogue ko aur chhota karo, matlab wahi rahe, "
        f"Roman script hi rakho, style: {style}. Zyada se zyada {max_chars} "
        "akshar. Sirf chhota version likho, aur kuch nahi.\n"
        f"Text: {translation}")
    payload = {"contents": [{"parts": [{"text": prompt}]}],
               "generationConfig": {"temperature": 0.3}}
    data = _post_generate(api_key, model, payload, settings=settings, pacer=pacer)
    text = _extract_text(data).strip().strip('"')
    return text or translation


def list_models(api_key: str) -> list:
    """GET models list; raises GeminiError with clean message."""
    try:
        with httpx.Client(timeout=30, **_client_kwargs()) as client:
            resp = client.get(f"{GEMINI_BASE}/models",
                              headers={"x-goog-api-key": api_key})
    except (httpx.HTTPError, httpx.InvalidURL):
        raise GeminiError("Network error — Gemini tak pahunch nahi paya. Internet check karo.")
    if resp.status_code == 429:
        raise QuotaError(QUOTA_MESSAGE)
    if resp.status_code != 200:
        raise GeminiError(_api_error_message(resp))
    try:
        data = resp.json()
    except Exception:
        raise GeminiError("Gemini ka jawab samajh nahi aaya.")
    models = []
    for m in data.get("models", []):
        methods = m.get("supportedGenerationMethods") or []
        if "generateContent" in methods:
            models.append(annotate_model(
                m.get("name", ""), m.get("displayName") or m.get("name", "")))
    # Recommended upar, paid sabse neeche
    models.sort(key=lambda m: (m["rank"], m["name"]))
    return models


def annotate_model(name: str, display_name: str = "") -> dict:
    """Model par recommendation badge / paid nishaan lagao.

    rank: 0 Flash-Lite (roz ka best, default salah), 1 gemini-3.8-flash
    (quality/mushkil page), 2 Hydrogen (tez dimaag, slow), 3 aam flash,
    4 baki, 9 paid (sabse neeche).
    """
    n = (name or "").lower().replace("models/", "")
    badge, rank, paid = "", 4, False
    if re.search(r"(^|[-_])(carbon|neon|pro|image)([-_0-9]|$)", n):
        badge, rank, paid = "Paid", 9, True
    elif "flash-lite" in n or n.endswith("-lite"):
        badge, rank = "Roz ka best (fast, zyada page)", 0
    elif "gemini-3.8-flash" in n:
        badge, rank = "Quality/mushkil page", 1
    elif "hydrogen" in n:
        badge, rank = "Tez dimaag, slow", 2
    elif "flash" in n:
        badge, rank = "Fast, achha balance", 3
    return {
        "name": name,
        "display_name": display_name or name,
        "badge": badge,
        "paid": paid,
        "recommended": rank <= 2,
        "rank": rank,
    }


def recommended_model(models: list):
    """Naya default salah: Flash-Lite, warna 3.8-flash, warna Hydrogen,
    warna pehla non-paid. Ye sirf salah hai — user ka pehle se chuna
    model isse zabardasti nahi badalta (keys_routes sirf khaali slot
    par auto-set karta hai)."""
    for wanted_rank in (0, 1, 2, 3):
        for m in models or []:
            if m.get("rank") == wanted_rank and not m.get("paid"):
                return m["name"]
    for m in models or []:
        if not m.get("paid"):
            return m["name"]
    return None
