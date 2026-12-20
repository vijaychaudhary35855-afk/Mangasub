"""Panel suraksha: bubble ki asal seema dhoondho, drawing ko haath mat lagao.

Purani dikkat: Gemini ka bubble_bbox aksar poore panel jitna bada aata tha.
Cleaner us poore hisse ke kaale pixel mitata tha (panel border, baal,
screentone sab) aur typesetter usi bade box me dev-size text likh deta tha
jo bubble se bahar nikal kar drawing dhak deta tha.

Ab:
1. Text ke aas-paas sabse chhota band contour (bubble/narration/sign ki
   border) dhoondho jo text ko ghere ho. Wahi asal bubble hai. Panel
   border wala vishal contour reject hota hai.
2. Bubble na mile to text box ko thoda sa hi bada karke bubble mano.
3. Drawing par wala text (sign/SFX/other) jiske peeche textured art ho aur
   koi band box na ho: use saaf hi mat karo — original rehne do, review
   nishaan lagao. Panel kharab karne se behtar hai text reh jaye.
"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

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


def refine_regions(image_path: Path, regions: list, settings: dict) -> list:
    img = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return regions
    height, width = img.shape
    dark = cv2.inRange(img, 0, 170)

    for region in regions or []:
        if region.get("preserve_original"):
            region.setdefault("safe_clean", False)
            continue
        text_px = _to_px(region["bbox"], width, height)
        tx1, ty1, tx2, ty2 = text_px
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
            # Peeche ki jagah kitni textured hai (drawing/screentone)?
            bx1, by1, bx2, by2 = _to_px(region["bubble_bbox"], width, height)
            crop = img[max(0, by1):by2, max(0, bx1):bx2]
            textured = crop.size > 0 and float(crop.std()) > 38
            rtype = region.get("region_type", "dialogue")
            if textured and rtype in ("sign", "sfx", "other"):
                # Drawing par text, band box nahi: panel bachao, haath mat lagao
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
