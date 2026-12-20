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
import time
from pathlib import Path

import httpx
from PIL import Image

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"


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
    pass


class ConfigError(GeminiError):
    """Missing key/model — job should pause, not fail every page."""
    pass


def _retry_base() -> float:
    try:
        return float(os.environ.get("MANGASUB_RETRY_BASE", "1.0"))
    except Exception:
        return 1.0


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


def _post_generate(api_key: str, model: str, payload: dict) -> dict:
    model_name = model.strip()
    if model_name.startswith("models/"):
        model_name = model_name[len("models/"):]
    url = f"{GEMINI_BASE}/models/{model_name}:generateContent"
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    last_exc = None
    for attempt in range(3):
        try:
            with httpx.Client(timeout=120, **_client_kwargs()) as client:
                resp = client.post(url, headers=headers, json=payload)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            last_exc = exc
            if attempt < 2:
                time.sleep(_retry_base() * (2 ** attempt))
                continue
            raise GeminiError("Network error — Gemini tak pahunch nahi paya. Internet check karke dobara try karo.")
        if resp.status_code == 429:
            raise QuotaError(QUOTA_MESSAGE)
        if resp.status_code >= 500:
            if attempt < 2:
                time.sleep(_retry_base() * (2 ** attempt))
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


def build_page_prompt(settings: dict, previous_context: str = "", glossary: str = "") -> str:
    style = STYLE_GUIDE.get(settings.get("style", "Natural"), STYLE_GUIDE["Natural"])
    translate_sfx = bool(settings.get("translate_sfx", False))
    preserve_sfx = settings.get("preserve_sfx", True) and not translate_sfx
    prompt = f"""You are a manga OCR + translation engine. Look at this manga page image.

Task:
1. Detect every ENGLISH text region on the page (dialogue bubbles, thought bubbles, narration boxes, signs). Ignore Japanese text.
2. For each region give its bounding box in normalized 0-1000 coordinates for the whole page: [x1, y1, x2, y2] where (0,0) is top-left and (1000,1000) is bottom-right. bbox should tightly cover the text itself. bubble_bbox should cover the whole speech bubble / box interior where translated text can be placed (same or larger than bbox).
3. Transcribe the English text exactly in original_text.
4. Translate it to Hinglish written in Roman script only (never Devanagari). Style: {style}. Keep character names as-is. Keep the emotion and length roughly similar to the original.
5. ENGLISH sound effects (SFX like BOOM, BAM, CRASH): region_type "sfx", preserve_original {"true" if preserve_sfx else "false"}, translation = {"original_text" if preserve_sfx else "Hinglish SFX (BOOM -> DHADAM, BAM -> DHAM, CRASH -> TADAK), utna hi chhota"}. Japanese text/SFX/signs ko bilkul haath mat lagao — unhe region me shamil hi mat karo.
6. region_type is one of: dialogue, thought, narration, sfx, sign, other.
7. reading_order: manga reading order (right-to-left, top-to-bottom), starting at 1.
8. confidence: 0.0-1.0, how sure you are about the transcription and box.
9. bold/italic: true if the original lettering looks bold/italic (shouting = bold).

Return ONLY JSON in exactly this shape:
{{"regions": [{{"original_text": "...", "translation": "...", "region_type": "dialogue", "bbox": [x1,y1,x2,y2], "bubble_bbox": [x1,y1,x2,y2], "reading_order": 1, "confidence": 0.95, "preserve_original": false, "bold": false, "italic": false}}]}}
If there is no English text, return {{"regions": []}}."""
    if previous_context:
        prompt += f"\n\nPrevious page dialogue (for context, do not re-translate):\n{previous_context[:2000]}"
    if glossary:
        prompt += f"\n\nGlossary — keep these translations consistent:\n{glossary[:2000]}"
    return prompt


def _gemini_image_b64(image_path: Path, max_px: int = 1600) -> str:
    """Gemini ko halki JPEG bhejo: max 1600px, quality 85.

    Poori 200dpi PNG ~2-3MB hoti hai; ye ~200-300KB reh jati hai, upload
    aur OCR dono tez. Coordinates 0-1000 normalized hain, isliye chhoti
    image se bubble ki jagah nahi badalti, aur 1600px par chhota text bhi
    saaf padha jata hai.
    """
    with Image.open(image_path) as img:
        img = img.convert("RGB")
        if max(img.size) > max_px:
            img.thumbnail((max_px, max_px), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def ocr_translate_page(image_path: Path, api_key: str, model: str, settings: dict,
                       previous_context: str = "", glossary: str = "") -> list:
    """Send page image to Gemini, return raw region dicts."""
    image_b64 = _gemini_image_b64(Path(image_path))
    payload = {
        "contents": [{
            "parts": [
                {"text": build_page_prompt(settings, previous_context, glossary)},
                {"inline_data": {"mime_type": "image/jpeg", "data": image_b64}},
            ]
        }],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.2,
        },
    }
    data = _post_generate(api_key, model, payload)
    text = _extract_text(data)
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
        text = text.strip()
    try:
        parsed = json.loads(text)
    except Exception:
        raise GeminiError("Gemini ka JSON jawab parse nahi hua. Page dobara process karo.")
    if isinstance(parsed, dict):
        regions = parsed.get("regions")
    elif isinstance(parsed, list):
        regions = parsed
    else:
        regions = None
    if not isinstance(regions, list):
        raise GeminiError("Gemini ke jawab me regions nahi mile. Page dobara process karo.")
    return regions


def retranslate_text(original_text: str, api_key: str, model: str, settings: dict,
                     context: str = "") -> str:
    style = STYLE_GUIDE.get(settings.get("style", "Natural"), STYLE_GUIDE["Natural"])
    prompt = (
        "Translate this manga dialogue from English to Hinglish in Roman script only "
        f"(never Devanagari). Style: {style}. Keep names as-is. "
        "Reply with ONLY the translation, nothing else.\n"
    )
    if context:
        prompt += f"Context: {context[:1000]}\n"
    prompt += f"Text: {original_text}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.3},
    }
    data = _post_generate(api_key, model, payload)
    text = _extract_text(data).strip().strip('"')
    if not text:
        raise GeminiError("Gemini ne khaali translation diya.")
    return text


def shorten_text(translation: str, api_key: str, model: str, settings: dict,
                 max_chars: int) -> str:
    """Bubble me fit na ho to wahi baat chhote shabdon me (ek hi koshish)."""
    style = STYLE_GUIDE.get(settings.get("style", "Natural"), STYLE_GUIDE["Natural"])
    prompt = (
        "Is Hinglish manga dialogue ko aur chhota karo, matlab wahi rahe, "
        f"Roman script hi rakho, style: {style}. Zyada se zyada {max_chars} "
        "akshar. Sirf chhota version likho, aur kuch nahi.\n"
        f"Text: {translation}")
    payload = {"contents": [{"parts": [{"text": prompt}]}],
               "generationConfig": {"temperature": 0.3}}
    data = _post_generate(api_key, model, payload)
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

    rank: 0 best, 1 sabse fast, 2 tez dimaag, 3 aam flash, 4 baki, 9 paid.
    """
    n = (name or "").lower().replace("models/", "")
    badge, rank, paid = "", 4, False
    if re.search(r"(^|[-_])(carbon|neon|pro|image)([-_0-9]|$)", n):
        badge, rank, paid = "Paid", 9, True
    elif "gemini-3.8-flash" in n and "lite" not in n:
        badge, rank = "Best (quality+speed)", 0
    elif "flash-lite" in n:
        badge, rank = "Sabse fast, zyada page ke liye", 1
    elif "gemini-4-hydrogen" in n or "hydrogen" in n:
        badge, rank = "Sabse tez dimaag, slow ho sakta hai", 2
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
    """Default chunav: 3.8-flash, warna flash-lite, warna pehla non-paid."""
    for m in models or []:
        if m.get("rank") == 0:
            return m["name"]
    for m in models or []:
        if m.get("rank") == 1:
            return m["name"]
    for m in models or []:
        if not m.get("paid"):
            return m["name"]
    return None
