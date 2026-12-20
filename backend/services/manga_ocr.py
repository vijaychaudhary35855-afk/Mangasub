"""OCR orchestration: pick active key/model, call Gemini, normalize regions."""
from __future__ import annotations

from pathlib import Path

from models.schemas import normalize_region
from services import ocr_boxes, panel_safe, storage, translator
from services.translator import ConfigError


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


def previous_context(project: dict, page_no: int) -> str:
    lines = []
    for page in project.get("pages", []):
        if page["page"] == page_no - 1:
            for r in sorted(page.get("regions", []), key=lambda r: r.get("reading_order", 0)):
                if r.get("original_text"):
                    lines.append(f"{r['original_text']} -> {r.get('translation', '')}")
    return "\n".join(lines)


def glossary(project: dict, page_no: int) -> str:
    seen = {}
    for page in project.get("pages", []):
        if page["page"] < page_no:
            for r in page.get("regions", []):
                orig = (r.get("original_text") or "").strip()
                trans = (r.get("translation") or "").strip()
                if orig and trans and len(orig) <= 40 and orig not in seen:
                    seen[orig] = trans
    return "\n".join(f"{k} = {v}" for k, v in list(seen.items())[:50])


def ocr_page(project: dict, page_no: int, image_path: Path, settings: dict) -> list:
    """Return normalized regions for one page via Gemini."""
    api_key, model = require_active_key_model()
    raw_regions = translator.ocr_translate_page(
        image_path, api_key, model, settings,
        previous_context=previous_context(project, page_no),
        glossary=glossary(project, page_no),
    )
    regions = [normalize_region(r, i, settings) for i, r in enumerate(raw_regions)]
    # Pakke box: RapidOCR line se bbox tight + asal line_height
    regions = ocr_boxes.match_regions(
        regions, ocr_boxes.detect_lines(Path(image_path), settings))
    # Panel suraksha: asal bubble seema, drawing par text ho to haath nahi
    regions = panel_safe.refine_regions(Path(image_path), regions, settings)
    regions = [normalize_region(r, i, settings) for i, r in enumerate(regions)]
    regions.sort(key=lambda r: r["reading_order"])
    for i, r in enumerate(regions):
        if not r["id"]:
            r["id"] = f"r{i + 1}"
    return regions
