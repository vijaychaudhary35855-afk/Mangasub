"""Pydantic schemas for MangaSub API (request bodies)."""
from __future__ import annotations

from typing import Any, List, Optional

from pydantic import BaseModel, Field


class SettingsIn(BaseModel):
    style: str = "Natural"
    font_family: str = "Comic Neue"
    font_size_pct: float = 100
    text_color: str = "#111111"
    alignment: str = "center"
    dpi: int = 200
    confidence_threshold: float = 0.7
    preserve_sfx: bool = True
    translate_sfx: bool = False
    ocr_refine: bool = True
    auto_translate: bool = True
    manual_review: bool = False
    # Speed/quality (Preferences): 0 = auto (model ke hisaab se page/call)
    pages_per_call: int = 0
    rate_pacing: bool = True
    gemini_image_px: int = 1280
    jpeg_quality: int = 80
    use_bubble_detector: bool = True
    use_inpaint_model: bool = True


DEFAULT_SETTINGS = SettingsIn().model_dump()


class ApiKeyIn(BaseModel):
    api_key: str


class ModelIn(BaseModel):
    model: str


class ProcessIn(BaseModel):
    pages: Optional[List[int]] = None


class GlossaryEntryIn(BaseModel):
    source: str = ""
    target: str = ""
    translation: Optional[str] = None


class GlossaryIn(BaseModel):
    """Glossary teen roop me aa sakti hai: text lines, entries list, ya map."""
    glossary: Optional[Any] = None
    entries: Optional[List[Any]] = None
    text: Optional[str] = None


class RegionIn(BaseModel):
    id: Optional[str] = None
    original_text: str = ""
    translation: str = ""
    region_type: str = "dialogue"
    bbox: List[float] = Field(default_factory=lambda: [0, 0, 1000, 1000])
    bubble_bbox: Optional[List[float]] = None
    polygon: Optional[List[List[float]]] = None
    reading_order: int = 0
    confidence: float = 1.0
    preserve_original: bool = False
    needs_review: bool = False
    font_size_pct: Optional[float] = None
    bold: bool = False
    italic: bool = False
    alignment: Optional[str] = None
    overflow: bool = False
    # prompt wala JSON format + panel-safe jaankari
    translated_text: Optional[str] = None
    type: Optional[str] = None
    x: Optional[float] = None
    y: Optional[float] = None
    width: Optional[float] = None
    height: Optional[float] = None
    ocr_text: str = ""
    ocr_confidence: Optional[float] = None
    line_height: Optional[float] = None
    bubble_shape: str = "rect"
    safe_clean: Optional[bool] = None


class RegionsIn(BaseModel):
    regions: List[RegionIn] = Field(default_factory=list)


def clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(value)))


def normalize_bbox(bbox: Any) -> List[float]:
    try:
        vals = [float(v) for v in list(bbox)[:4]]
    except Exception:
        vals = [0.0, 0.0, 1000.0, 1000.0]
    while len(vals) < 4:
        vals.append(1000.0)
    x1, y1, x2, y2 = vals
    x1, x2 = sorted((clamp(x1, 0, 1000), clamp(x2, 0, 1000)))
    y1, y2 = sorted((clamp(y1, 0, 1000), clamp(y2, 0, 1000)))
    if x2 - x1 < 1:
        x2 = min(1000.0, x1 + 1)
    if y2 - y1 < 1:
        y2 = min(1000.0, y1 + 1)
    return [round(x1, 2), round(y1, 2), round(x2, 2), round(y2, 2)]


REGION_TYPES = {"dialogue", "thought", "narration", "sfx", "sign", "other"}


def normalize_region(raw: Any, index: int = 0, settings: Optional[dict] = None) -> dict:
    """Turn any dict-like region into the exact contract schema."""
    settings = settings or {}
    if hasattr(raw, "model_dump"):
        raw = raw.model_dump()
    raw = dict(raw or {})
    if not raw.get("translation") and raw.get("translated_text"):
        raw["translation"] = raw["translated_text"]
    if raw.get("type") and not raw.get("region_type"):
        t = str(raw["type"]).lower()
        raw["region_type"] = {"speech_bubble": "dialogue", "thought_bubble": "thought",
                              "narration_box": "narration"}.get(t, t)
    if not raw.get("bbox") and raw.get("x") is not None:
        raw["bbox"] = [raw.get("x", 0), raw.get("y", 0),
                       float(raw.get("x", 0)) + float(raw.get("width", 0)),
                       float(raw.get("y", 0)) + float(raw.get("height", 0))]
    bbox = normalize_bbox(raw.get("bbox"))
    bubble = normalize_bbox(raw.get("bubble_bbox") or bbox)
    polygon = raw.get("polygon")
    if not polygon or not isinstance(polygon, list):
        polygon = [
            [bbox[0], bbox[1]],
            [bbox[2], bbox[1]],
            [bbox[2], bbox[3]],
            [bbox[0], bbox[3]],
        ]
    else:
        clean_poly = []
        for pt in polygon:
            try:
                clean_poly.append([round(clamp(float(pt[0]), 0, 1000), 2),
                                   round(clamp(float(pt[1]), 0, 1000), 2)])
            except Exception:
                continue
        polygon = clean_poly or [[bbox[0], bbox[1]], [bbox[2], bbox[1]],
                                 [bbox[2], bbox[3]], [bbox[0], bbox[3]]]
    rtype = str(raw.get("region_type") or "dialogue").lower()
    if rtype not in REGION_TYPES:
        rtype = "dialogue"
    try:
        confidence = clamp(float(raw.get("confidence", 1.0)), 0, 1)
    except Exception:
        confidence = 1.0
    threshold = settings.get("confidence_threshold", 0.7)
    try:
        threshold = float(threshold)
    except Exception:
        threshold = 0.7
    if threshold > 1:  # allow 0-100 style values
        threshold = threshold / 100.0
    preserve = bool(raw.get("preserve_original", False))
    if rtype == "sfx" and settings.get("preserve_sfx", True) \
            and not settings.get("translate_sfx", False):
        preserve = True
    if rtype == "sfx" and settings.get("translate_sfx", False):
        preserve = False
    font_pct = raw.get("font_size_pct")
    if font_pct is None:
        font_pct = settings.get("font_size_pct", 100)
    alignment = raw.get("alignment") or settings.get("alignment", "center")
    if alignment not in ("left", "center", "right"):
        alignment = "center"
    return {
        "id": str(raw.get("id") or f"r{index + 1}"),
        "original_text": str(raw.get("original_text") or ""),
        "translation": str(raw.get("translation") or ""),
        "region_type": rtype,
        "bbox": bbox,
        "bubble_bbox": bubble,
        "polygon": polygon,
        "reading_order": int(raw.get("reading_order") or (index + 1)),
        "confidence": round(confidence, 4),
        "preserve_original": preserve,
        "needs_review": bool(raw.get("needs_review", False)) or confidence < threshold,
        "font_size_pct": round(clamp(float(font_pct), 70, 110), 2),
        "bold": bool(raw.get("bold", False)),
        "italic": bool(raw.get("italic", False)),
        "alignment": alignment,
        "overflow": bool(raw.get("overflow", False)),
        # prompt wala format (id/original/translated/x/y/width/height/type)
        "translated_text": str(raw.get("translation") or ""),
        "type": {"dialogue": "speech_bubble", "thought": "thought_bubble",
                 "narration": "narration_box"}.get(rtype, rtype),
        "x": bbox[0], "y": bbox[1],
        "width": round(bbox[2] - bbox[0], 2), "height": round(bbox[3] - bbox[1], 2),
        "ocr_text": str(raw.get("ocr_text") or ""),
        "ocr_confidence": raw.get("ocr_confidence"),
        "line_height": raw.get("line_height"),
        "bubble_shape": raw.get("bubble_shape") or "rect",
        "safe_clean": raw.get("safe_clean"),
    }
