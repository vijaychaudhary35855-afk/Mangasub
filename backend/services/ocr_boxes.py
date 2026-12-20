"""Free OCR bounding boxes (RapidOCR / ONNX) — Gemini ke andaze ko pakka karo.

Kyun RapidOCR: Tesseract ko system binary chahiye jo Render free par nahi
milta; PaddleOCR/EasyOCR torch ke saath 512MB RAM se bahar chale jate hain.
RapidOCR ka ONNX model halka hai. Nap kar dekha (synthetic manga page):
800px chaudi image par ~2.7s, ~290MB RSS, saari line ke box sahi mile.
Isliye: image max 800px tak chhoti karke, ek samay par EK hi OCR (lock),
lazy load. Fail ho to khaali list — kaam rukta nahi, OpenCV refinement
(panel_safe) akela bhi box tight kar deta hai. Band karna ho to
MANGASUB_RAPIDOCR=0 ya Preferences me ocr_refine band karo.
"""
from __future__ import annotations

import os
import re
import threading
from pathlib import Path

try:
    # Ek samay par ek hi bhaari model: RapidOCR, bubble detector aur
    # MI-GAN inpaint teeno ek hi lock saajha karte hain (512MB RAM).
    from services import bubble_detector as _bubble
    from services.bubble_detector import MODEL_LOCK as _lock
    from services import runtime_guard as _runtime
except ImportError:
    try:
        import bubble_detector as _bubble  # type: ignore
        from bubble_detector import MODEL_LOCK as _lock  # type: ignore
        import runtime_guard as _runtime  # type: ignore
    except ImportError:
        _bubble = None
        _runtime = None
        _lock = threading.Lock()

_engine = None
_engine_failed = False
# Render par engine load se pehle itni khaali RAM pakki karo, warna
# OCR chhodo (Gemini box + panel_safe fallback) — instance na mare.
_RENDER_MIN_FREE_MB = 150.0


def _enabled(settings: dict) -> bool:
    if os.environ.get("MANGASUB_RAPIDOCR", "1") == "0":
        return False
    # Render free 512MB: RapidOCR engine (~290MB) + opencv/PIL/Gemini
    # payload milkar instance restart kar deta hai (20 Dec live saboot:
    # job ke 13s baad restart, fir har ~70s). Render par default band,
    # Gemini box + panel_safe OpenCV fallback chalega. Chalu karna ho
    # to env MANGASUB_RAPIDOCR=1 pakka set karo.
    if (_runtime is not None and _runtime.is_render()
            and os.environ.get("MANGASUB_RAPIDOCR") != "1"):
        return False
    return bool((settings or {}).get("ocr_refine", True))


def _get_engine():
    global _engine, _engine_failed
    if _engine is not None or _engine_failed:
        return _engine
    if (_runtime is not None and _runtime.is_render()
            and _bubble is not None
            and not _bubble.enough_ram(_RENDER_MIN_FREE_MB)):
        # RAM kam: is baar OCR chhodo, permanent band nahi — RAM khaali
        # ho to agle page par engine load ho jayega.
        return None
    try:
        from rapidocr_onnxruntime import RapidOCR
        _engine = RapidOCR()
    except Exception:
        _engine_failed = True  # load fail = is process me band
        _engine = None
    return _engine


def detect_lines(image_path: Path, settings: dict) -> list:
    """Line-wise OCR: [{text, score, bbox:[x1,y1,x2,y2] 0-1000}]."""
    if not _enabled(settings):
        return []
    try:
        import cv2
        img = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
        if img is None:
            return []
        height, width = img.shape[:2]
        max_px = int(os.environ.get("MANGASUB_OCR_MAX_PX", "800"))
        scale = 1.0
        if width > max_px:
            scale = max_px / float(width)
            img = cv2.resize(img, (max_px, int(height * scale)),
                             interpolation=cv2.INTER_AREA)
        with _lock:  # 512MB RAM: ek samay par ek hi OCR
            engine = _get_engine()
            if engine is None:
                return []
            result, _ = engine(img)
    except Exception:
        return []
    lines = []
    for item in result or []:
        try:
            box, text, score = item[0], str(item[1]).strip(), float(item[2])
        except Exception:
            continue
        if not text or score < 0.5:
            continue
        xs = [float(p[0]) / scale for p in box]
        ys = [float(p[1]) / scale for p in box]
        lines.append({
            "text": text,
            "score": round(score, 4),
            "bbox": [round(min(xs) / width * 1000, 2), round(min(ys) / height * 1000, 2),
                     round(max(xs) / width * 1000, 2), round(max(ys) / height * 1000, 2)],
        })
    return lines


def _tokens(text: str) -> set:
    return set(re.findall(r"[a-z0-9']+", (text or "").lower()))


def _center(bbox):
    return ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0)


def _inside(point, bbox, pad=0.0):
    return (bbox[0] - pad <= point[0] <= bbox[2] + pad
            and bbox[1] - pad <= point[1] <= bbox[3] + pad)


def match_regions(regions: list, lines: list) -> list:
    """Har Gemini region ko uski asal OCR line(s) se jodo.

    Match = line ka center region ke bubble/bbox ke andar + shabdon ka mel.
    Match mile to bbox OCR line ke union se tight ho jata hai aur
    line_height (asli akshar ki unchai) mil jati hai — typesetter isi se
    font size bandhta hai, taaki text bubble se bada na bane.
    """
    if not lines:
        return regions
    used = set()
    for region in regions:
        bubble = region.get("bubble_bbox") or region["bbox"]
        orig_tokens = _tokens(region.get("original_text"))
        scored = []
        for i, line in enumerate(lines):
            if i in used:
                continue
            center = _center(line["bbox"])
            in_bubble = _inside(center, bubble, pad=30)
            in_bbox = _inside(center, region["bbox"], pad=40)
            overlap = len(orig_tokens & _tokens(line["text"]))
            if not (in_bubble or in_bbox or overlap >= 2):
                continue
            score = overlap * 3 + (2 if in_bbox else 0) + (1 if in_bubble else 0)
            scored.append((score, i))
        if not scored:
            continue
        scored.sort(reverse=True)
        best = scored[0][0]
        chosen = [i for s, i in scored if s >= max(2, best - 3)]
        # sirf wahi line lo jo region ke aas-paas hain (dusri bubble ki nahi)
        chosen = [i for i in chosen
                  if _inside(_center(lines[i]["bbox"]), bubble, pad=60)
                  or len(orig_tokens & _tokens(lines[i]["text"])) >= 2]
        if not chosen:
            continue
        for i in chosen:
            used.add(i)
        boxes = [lines[i]["bbox"] for i in chosen]
        region["bbox"] = [round(min(b[0] for b in boxes), 2),
                          round(min(b[1] for b in boxes), 2),
                          round(max(b[2] for b in boxes), 2),
                          round(max(b[3] for b in boxes), 2)]
        heights = sorted(b[3] - b[1] for b in boxes)
        region["line_height"] = round(heights[len(heights) // 2], 2)
        region["ocr_text"] = " ".join(lines[i]["text"] for i in sorted(chosen))
        region["ocr_confidence"] = round(
            sum(lines[i]["score"] for i in chosen) / len(chosen), 4)
    return regions
