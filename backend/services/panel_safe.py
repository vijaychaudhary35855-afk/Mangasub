"""Panel suraksha: bubble ki asal seema dhoondho, drawing ko haath mat lagao.

Purani dikkat: Gemini ka bubble_bbox aksar poore panel jitna bada aata tha.
Cleaner us poore hisse ke kaale pixel mitata tha (panel border, baal,
screentone sab) aur typesetter usi bade box me dev-size text likh deta tha
jo bubble se bahar nikal kar drawing dhak deta tha.

Ab pehle bubble detector model (bubble_detector.py) page par bubble /
bubble-text / khula-text (text_free) alag pehchanta hai:
1. Region kisi detector bubble ke andar ho to wahi asal seema hai
   (contour mile to usse aur tight kar lo). Panel jitna bada box
   phir bhi reject hota hai.
2. text_free (SFX / drawing par khula text) default chhod diya jata
   hai — Japanese SFX niyam auto. Sirf tab saaf hoga jab settings me
   SFX translate karna saaf bola gaya ho aur peeche ki jagah saadi ho
   ya model inpaint ke liye surakshit ho.
3. Detector fail/band ho ya kuch na mile to purana rasta: text ke
   aas-paas sabse chhota band contour (bubble border), warna text box
   ko thoda bada karke seema, aur textured drawing par wala sign/SFX
   saaf hi mat karo — original rehne do, review nishaan lagao.
   Panel kharab karne se behtar hai text reh jaye.
"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

try:
    from services import bubble_detector
except ImportError:  # seedha module ke roop me chale to
    try:
        import bubble_detector  # type: ignore
    except ImportError:
        bubble_detector = None  # type: ignore

try:
    cv2.setNumThreads(2)
except Exception:
    pass


def _to_px(bbox, width, height):
    return (int(bbox[0] / 1000.0 * width), int(bbox[1] / 1000.0 * height),
            int(bbox[2] / 1000.0 * width), int(bbox[3] / 1000.0 * height))


def _to_norm(x1, y1, x2, y2, width, height):
    return [round(max(0, x1) / width * 1000, 2), round(max(0, y1) / height * 1000, 2),
            round(min(width, x2) / width * 1000, 2), round(min(height, y2) / height * 1000, 2)]


def _find_bubble_contour(dark, text_px, width, height, prior_px=None):
    """Text ko gherne wala sabse chhota band contour (bubble border)."""
    tx1, ty1, tx2, ty2 = text_px
    text_area = max(1, (tx2 - tx1) * (ty2 - ty1))
    # TREE: bubble border panel/art se judi ho to bhi andar wala contour mile
    contours, _ = cv2.findContours(dark, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
    best = None
    for cnt in contours:
        x, y, w, h = cv2.boundingRect(cnt)
        if w < (tx2 - tx1) * 1.05 or h < (ty2 - ty1) * 1.05:
            continue
        # text lagbhag poora andar ho
        if x > tx1 + 4 or y > ty1 + 4 or x + w < tx2 - 4 or y + h < ty2 - 4:
            continue
        area = w * h
        if area > 7 * text_area:       # panel / poori drawing wala contour
            continue
        if w > 0.72 * width or h > 0.42 * height:
            continue
        if prior_px:
            prior_area = max(1, (prior_px[2] - prior_px[0]) * (prior_px[3] - prior_px[1]))
            if area > 3.0 * prior_area:  # Gemini bubble se 3x bada = panel hai
                continue
        if best is None or area < best[0]:
            extent = cv2.contourArea(cnt) / float(area) if area else 0
            best = (area, x, y, w, h, extent)
    return best


def _center(bbox):
    return ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0)


def _area(bbox):
    return max(0.0, bbox[2] - bbox[0]) * max(0.0, bbox[3] - bbox[1])


def _match_detection(detections, region_bbox, label):
    """Region ke center ko gherne wala sabse chhota detector box."""
    cx, cy = _center(region_bbox)
    best = None
    for det in detections:
        if det.get("label") != label:
            continue
        box = det["bbox"]
        if not (box[0] - 20 <= cx <= box[2] + 20
                and box[1] - 20 <= cy <= box[3] + 20):
            continue
        if best is None or _area(box) < _area(best["bbox"]):
            best = det
    return best


def _is_textured(img, bbox_norm, width, height):
    bx1, by1, bx2, by2 = _to_px(bbox_norm, width, height)
    crop = img[max(0, by1):by2, max(0, bx1):bx2]
    return crop.size > 0 and float(crop.std()) > 38


def _tighten_with_text_box(region, detections):
    """Gemini ka dheela text box detector ke text_bubble se tight karo."""
    det = _match_detection(detections, region["bbox"], "text_bubble")
    if not det:
        return
    box = det["bbox"]
    # Sirf tab badlo jab asal text box detector wale se kaafi bada ho,
    # warna OCR/Gemini wala box hi rehne do (galat shrink se bacho).
    if _area(region["bbox"]) > 2.5 * max(1.0, _area(box)):
        region["bbox"] = list(box)


def refine_regions(image_path: Path, regions: list, settings: dict) -> list:
    img = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return regions
    height, width = img.shape
    dark = cv2.inRange(img, 0, 170)
    settings = settings or {}

    detections = []
    if bubble_detector is not None:
        try:
            detections = bubble_detector.detect(Path(image_path), settings)
        except Exception:
            detections = []  # detector fail = purana contour rasta

    for region in regions or []:
        if region.get("preserve_original"):
            region.setdefault("safe_clean", False)
            continue
        text_px = _to_px(region["bbox"], width, height)
        tx1, ty1, tx2, ty2 = text_px
        rtype = region.get("region_type", "dialogue")
        handled = False

        bubble_det = _match_detection(detections, region["bbox"], "bubble")
        if bubble_det:
            box = bubble_det["bbox"]
            # Panel jitna bada box bubble nahi ho sakta — suraksha pehle
            if (box[2] - box[0]) <= 850 and (box[3] - box[1]) <= 600:
                _tighten_with_text_box(region, detections)
                text_px = _to_px(region["bbox"], width, height)
                prior_px = _to_px(box, width, height)
                found = _find_bubble_contour(dark, text_px, width, height, prior_px)
                if found:
                    _, x, y, w, h, extent = found
                    inset = max(5, int(min(w, h) * 0.03))
                    region["bubble_bbox"] = _to_norm(
                        x + inset, y + inset, x + w - inset, y + h - inset,
                        width, height)
                    region["bubble_shape"] = "ellipse" if extent < 0.86 else "rect"
                else:
                    inset_x = max(4.0, (box[2] - box[0]) * 0.02)
                    inset_y = max(4.0, (box[3] - box[1]) * 0.02)
                    region["bubble_bbox"] = [
                        round(box[0] + inset_x, 2), round(box[1] + inset_y, 2),
                        round(box[2] - inset_x, 2), round(box[3] - inset_y, 2)]
                    region["bubble_shape"] = (
                        "ellipse" if rtype in ("dialogue", "thought") else "rect")
                region["safe_clean"] = True
                region["detector_label"] = "bubble"
                handled = True

        if not handled:
            free_det = _match_detection(detections, region["bbox"], "text_free")
            if free_det:
                region["detector_label"] = "text_free"
                textured = _is_textured(img, region["bbox"], width, height)
                sfx_translate = bool(settings.get("translate_sfx")) and not bool(
                    settings.get("preserve_sfx", True))
                if rtype == "sfx" and not sfx_translate:
                    # Khula SFX default chhodo (Japanese SFX niyam auto)
                    region["preserve_original"] = True
                    region["needs_review"] = True
                    region["safe_clean"] = False
                    handled = True
                elif textured and rtype in ("sign", "sfx", "other"):
                    # Drawing par khula text: panel bachao, haath mat lagao
                    region["preserve_original"] = True
                    region["needs_review"] = True
                    region["safe_clean"] = False
                    handled = True
                elif textured:
                    # Dialogue/narration drawing par hai: seema text box
                    # jitni hi, safai sirf akshar par (model/OpenCV crop)
                    pad_x = int((tx2 - tx1) * 0.06) + 4
                    pad_y = int((ty2 - ty1) * 0.18) + 4
                    region["bubble_bbox"] = _to_norm(
                        tx1 - pad_x, ty1 - pad_y, tx2 + pad_x, ty2 + pad_y,
                        width, height)
                    region["bubble_shape"] = "rect"
                    region["safe_clean"] = True
                    region["needs_review"] = True
                    handled = True
                # Saadi jagah par khula text: neeche wala aam rasta chalega

        if not handled:
            prior_px = _to_px(region.get('bubble_bbox') or region['bbox'], width, height)
            found = _find_bubble_contour(dark, text_px, width, height, prior_px)
            if found:
                _, x, y, w, h, extent = found
                inset = max(5, int(min(w, h) * 0.03))
                region["bubble_bbox"] = _to_norm(x + inset, y + inset,
                                                 x + w - inset, y + h - inset,
                                                 width, height)
                region["bubble_shape"] = "ellipse" if extent < 0.86 else "rect"
                region["safe_clean"] = True
            else:
                # Band bubble nahi mila: text box ko thoda bada karke hi seema
                # mano, Gemini ke bade bubble_bbox par bharosa mat karo.
                pad_x = int((tx2 - tx1) * 0.16) + 6
                pad_y = int((ty2 - ty1) * 0.45) + 6
                region["bubble_bbox"] = _to_norm(tx1 - pad_x, ty1 - pad_y,
                                                 tx2 + pad_x, ty2 + pad_y,
                                                 width, height)
                region["bubble_shape"] = "rect"
                textured = _is_textured(img, region["bubble_bbox"], width, height)
                if textured and rtype in ("sign", "sfx", "other"):
                    # Drawing par text, band box nahi: panel bachao
                    region["preserve_original"] = True
                    region["needs_review"] = True
                    region["safe_clean"] = False
                else:
                    region["safe_clean"] = True
                    if textured:
                        region["needs_review"] = True
        # line_height na mili ho to text box se andaza (typesetter ka cap)
        if not region.get("line_height"):
            lines = max(1, (region.get("original_text") or "").count("\n") + 1)
            region["line_height"] = round(
                (region["bbox"][3] - region["bbox"][1]) / lines, 2)
    return regions
