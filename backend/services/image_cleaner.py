"""Original English text saaf karo — sirf akshar ke pixel, panel kabhi nahi.

Panel-safe niyam:
- Mask sirf refined text bbox ke andar banta hai, bubble ke andar tak
  simit rehta hai (border se door), poore bubble/panel par kabhi nahi.
- Sirf akshar jaise component mitein: unchai asal line_height ke aas-paas,
  lambi patli line (panel/bubble border, baal, drawing line) reject,
  bahut bada component (chehra/drawing) reject.
- Flat bubble me background rang se bharo; textured par sirf akshar ke
  stroke par halka inpaint (radius 2). Safed dabba kabhi nahi.
- safe_clean False / preserve_original wala region chhua hi nahi jata.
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
    return (max(0, int(bbox[0] / 1000.0 * width)),
            max(0, int(bbox[1] / 1000.0 * height)),
            min(width, int(bbox[2] / 1000.0 * width)),
            min(height, int(bbox[3] / 1000.0 * height)))


def _letter_mask(crop_gray: np.ndarray, line_h_px: float) -> np.ndarray:
    """Sirf akshar wale component ka mask; line/drawing reject."""
    h, w = crop_gray.shape
    block = max(11, (min(h, w) // 2) | 1)
    block = min(block, 51)
    adaptive = cv2.adaptiveThreshold(
        crop_gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY_INV, block, 12)
    dark = cv2.inRange(crop_gray, 0, 180)
    raw = cv2.bitwise_and(adaptive, dark)
    mask = np.zeros_like(raw)
    num, labels, stats, _ = cv2.connectedComponentsWithStats(raw, connectivity=8)
    for lab in range(1, num):
        x, y, cw, ch, area = stats[lab]
        if ch < 3 or area < 3:
            continue
        # lambi patli line = panel/bubble border ya drawing line, akshar nahi
        if cw > 3.2 * ch and ch < 0.35 * line_h_px:
            continue
        # bahut uncha/bada = drawing (chehra, baal), akshar nahi
        if ch > 1.7 * line_h_px and area > 0.02 * h * w:
            continue
        if area > 0.10 * h * w:
            continue
        # crop kinare ko chhuti lambi line bhi border hi hai
        touches = x == 0 or y == 0 or x + cw >= w or y + ch >= h
        if touches and (cw > 0.85 * w or ch > 0.85 * h):
            continue
        mask[labels == lab] = 255
    # akshar ke kinare ka halka gray bhi saaf ho, par sirf 1px
    mask = cv2.dilate(mask, np.ones((3, 3), np.uint8), iterations=1)
    return mask


def clean_image(input_path: Path, output_path: Path, regions: list) -> Path:
    img = cv2.imread(str(input_path), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"Page image padh nahi paya: {input_path}")
    height, width = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    result = img.copy()
    inpaint_mask = np.zeros((height, width), dtype=np.uint8)

    for region in regions or []:
        if region.get("preserve_original") or region.get("safe_clean") is False:
            continue
        # Mask ka dayra: sirf text bbox + chhota pad, bubble ke andar band
        tx1, ty1, tx2, ty2 = _to_px(region.get("bbox") or [0, 0, 1000, 1000],
                                    width, height)
        pad = max(3, int(height * 0.004))
        x1, y1 = max(0, tx1 - pad), max(0, ty1 - pad)
        x2, y2 = min(width, tx2 + pad), min(height, ty2 + pad)
        bubble = region.get("bubble_bbox")
        if bubble:
            bx1, by1, bx2, by2 = _to_px(bubble, width, height)
            # bubble border se 3px door raho — border kabhi na mite
            x1, y1 = max(x1, bx1 + 3), max(y1, by1 + 3)
            x2, y2 = min(x2, bx2 - 3), min(y2, by2 - 3)
        if x2 - x1 < 4 or y2 - y1 < 4:
            continue
        line_h = float(region.get("line_height") or 0) / 1000.0 * height
        if line_h < 6:
            line_h = max(10.0, (ty2 - ty1) / 2.0)
        crop_gray = gray[y1:y2, x1:x2]
        mask = _letter_mask(crop_gray, line_h)
        if bubble and region.get("bubble_shape") == "ellipse":
            # oval ke kone border ke paas hain — mask ko ande ke andar bandho
            yy, xx = np.mgrid[y1:y2, x1:x2]
            cx, cy = (bx1 + bx2) / 2.0, (by1 + by2) / 2.0
            rx, ry = max(1.0, (bx2 - bx1) / 2.0 * 0.94), max(1.0, (by2 - by1) / 2.0 * 0.94)
            mask[((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2 > 1.0] = 0
        if not mask.any():
            continue
        # Bubble ke andar ke background ka rang/texture napo
        if bubble:
            bx1, by1, bx2, by2 = _to_px(bubble, width, height)
            inner = gray[by1:by2, bx1:bx2]
            bg_pixels = inner[inner > 120] if inner.size else np.array([])
        else:
            bg_pixels = crop_gray[mask == 0]
        flat = bg_pixels.size > 50 and float(bg_pixels.std()) < 26
        if flat:
            crop = result[y1:y2, x1:x2]
            bg_crop = img[by1:by2, bx1:bx2] if bubble else img[y1:y2, x1:x2]
            light = bg_crop[gray[by1:by2, bx1:bx2] > 120] if bubble else bg_crop[mask == 0]
            colour = np.median(light.reshape(-1, 3), axis=0) if light.size else np.array([255, 255, 255])
            crop[mask > 0] = colour.astype(np.uint8)
            result[y1:y2, x1:x2] = crop
        else:
            inpaint_mask[y1:y2, x1:x2] = cv2.bitwise_or(
                inpaint_mask[y1:y2, x1:x2], mask)

    if inpaint_mask.any():
        ys, xs = np.where(inpaint_mask > 0)
        margin = 10
        x1 = max(0, int(xs.min()) - margin)
        x2 = min(width, int(xs.max()) + margin + 1)
        y1 = max(0, int(ys.min()) - margin)
        y2 = min(height, int(ys.max()) + margin + 1)
        result[y1:y2, x1:x2] = cv2.inpaint(
            result[y1:y2, x1:x2], inpaint_mask[y1:y2, x1:x2], 2, cv2.INPAINT_TELEA)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(output_path), result, [cv2.IMWRITE_PNG_COMPRESSION, 1]):
        raise ValueError(f"Cleaned image save nahi hua: {output_path}")
    return output_path
