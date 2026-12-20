"""Original English text saaf karo — sirf akshar ke pixel, panel kabhi nahi.

Panel-safe niyam:
- Mask sirf refined text bbox ke andar banta hai, bubble ke andar tak
  simit rehta hai (border se door), poore bubble/panel par kabhi nahi.
- Sirf akshar jaise component mitein: unchai asal line_height ke aas-paas,
  lambi patli line (panel/bubble border, baal, drawing line) reject,
  bahut bada component (chehra/drawing) reject.
- Saade (ek-rang) bubble me solid fill shortcut: background rang bharo,
  model chalao hi mat. Safed dabba kabhi nahi — rang asal bubble se
  nap kar liya jata hai.
- Drawing/screentone (textured) par mask 2px bada karke chhote crop
  (zyada se zyada 512px) me MI-GAN inpaint model; model ke pixel sirf
  mask ke andar hi lagte hain, bahar ki drawing/border chhuta nahi.
  Model fail/band/RAM-kam ho to OpenCV inpaint fallback, wahi crop.
- safe_clean False / preserve_original wala region chhua hi nahi jata.
"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

try:
    from services import inpaint_model
except ImportError:  # seedha module ke roop me chale to
    try:
        import inpaint_model  # type: ignore
    except ImportError:
        inpaint_model = None  # type: ignore

try:
    import os as _os
    # Render (512MB, kam CPU) par cv2 ek hi thread — RAM/CPU halka.
    cv2.setNumThreads(1 if _os.environ.get("RENDER") else 2)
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
    # Har component ka ausat rang: screentone ke gray dot akshar nahi hain
    flat_labels = labels.ravel()
    counts = np.bincount(flat_labels, minlength=num)
    sums = np.bincount(flat_labels, weights=crop_gray.ravel().astype(np.float64),
                       minlength=num)
    means = sums / np.maximum(counts, 1)
    for lab in range(1, num):
        x, y, cw, ch, area = stats[lab]
        if ch < 3 or area < 3:
            continue
        # Chhota gray gola = screentone dot, akshar nahi (kaala chhota
        # nishaan jaise '.' ya "'" bacha rahega, wo akshar ka hissa hai)
        if (ch < 0.16 * line_h_px and cw < 0.16 * line_h_px
                and means[lab] > 100):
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
    # akshar ke kinare ka halka gray bhi saaf ho (kul 2px dilation
    # clean_image me hota hai, bubble seema ke andar band karke)
    mask = cv2.dilate(mask, np.ones((3, 3), np.uint8), iterations=1)
    return mask


def _composite_mask_only(result, x1, y1, filled_crop, mask):
    """filled_crop ke pixel sirf mask ke andar lagao, kinara halka ghulao."""
    crop = result[y1:y1 + mask.shape[0], x1:x1 + mask.shape[1]]
    alpha = cv2.GaussianBlur(mask, (5, 5), 0).astype(np.float32) / 255.0
    alpha[mask == 0] = 0.0  # mask ke bahar ek pixel bhi nahi badlega
    alpha = alpha[:, :, None]
    blended = (filled_crop.astype(np.float32) * alpha
               + crop.astype(np.float32) * (1.0 - alpha))
    result[y1:y1 + mask.shape[0], x1:x1 + mask.shape[1]] = blended.astype(np.uint8)


def _inpaint_region(result, bounds, mask, bubble_bounds, settings):
    """Ek textured region ka crop-wise inpaint: MI-GAN, warna OpenCV."""
    height, width = result.shape[:2]
    x1, y1, x2, y2 = bounds
    # Model ko aas-paas ka mahaul dikhao, par bubble seema se bahar nahi
    margin = int(min(64, max(16, 0.35 * max(x2 - x1, y2 - y1))))
    cx1, cy1 = max(0, x1 - margin), max(0, y1 - margin)
    cx2, cy2 = min(width, x2 + margin), min(height, y2 + margin)
    if bubble_bounds:
        bx1, by1, bx2, by2 = bubble_bounds
        cx1, cy1 = max(cx1, bx1 + 2), max(cy1, by1 + 2)
        cx2, cy2 = min(cx2, bx2 - 2), min(cy2, by2 - 2)
    crop = result[cy1:cy2, cx1:cx2].copy()
    crop_mask = np.zeros(crop.shape[:2], dtype=np.uint8)
    crop_mask[y1 - cy1:y2 - cy1, x1 - cx1:x2 - cx1] = mask

    filled = None
    if inpaint_model is not None and int((mask > 0).sum()) >= 200:
        filled = inpaint_model.inpaint_crop(crop, crop_mask, settings)
    if filled is None:  # model fail/band/RAM-kam: OpenCV fallback
        filled = cv2.inpaint(crop, crop_mask, 3, cv2.INPAINT_TELEA)
    _composite_mask_only(result, cx1, cy1, filled, crop_mask)


def clean_image(input_path: Path, output_path: Path, regions: list,
                settings: dict | None = None) -> Path:
    img = cv2.imread(str(input_path), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"Page image padh nahi paya: {input_path}")
    height, width = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    result = img.copy()
    textured_jobs = []  # (bounds, mask, bubble_bounds)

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
        bubble_bounds = None
        if bubble:
            bx1, by1, bx2, by2 = _to_px(bubble, width, height)
            bubble_bounds = (bx1, by1, bx2, by2)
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
        # Mask kul 2px bada (akshar kinare saaf hon), seema ke andar band
        mask = cv2.dilate(mask, np.ones((3, 3), np.uint8), iterations=1)
        if bubble_bounds:
            bx1, by1, bx2, by2 = bubble_bounds
            # Jahan crop bubble seema ko chhuta hai wahan 2px aur door raho
            if x1 <= bx1 + 3:
                mask[:, :2] = 0
            if y1 <= by1 + 3:
                mask[:2, :] = 0
            if x2 >= bx2 - 3:
                mask[:, -2:] = 0
            if y2 >= by2 - 3:
                mask[-2:, :] = 0
            if region.get("bubble_shape") == "ellipse":
                # oval ke kone border ke paas hain — mask ande ke andar bandho
                yy, xx = np.mgrid[y1:y2, x1:x2]
                cx, cy = (bx1 + bx2) / 2.0, (by1 + by2) / 2.0
                rx = max(1.0, (bx2 - bx1) / 2.0 * 0.94)
                ry = max(1.0, (by2 - by1) / 2.0 * 0.94)
                mask[((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2 > 1.0] = 0
        if not mask.any():
            continue
        # Bubble ke andar ke background ka rang/texture napo. Akshar
        # (bahut kaale) chhodo, par screentone ke beech wale gray ko
        # ginna zaroori hai warna tone wali jagah bhi saadi lagti hai
        # aur solid fill se dot pattern toot jata hai.
        if bubble_bounds:
            bx1, by1, bx2, by2 = bubble_bounds
            inner = gray[by1:by2, bx1:bx2]
            bg_pixels = inner[inner > 80] if inner.size else np.array([])
        else:
            bg_pixels = crop_gray[mask == 0]
        flat = bg_pixels.size > 50 and float(bg_pixels.std()) < 26
        if flat:
            # Solid fill shortcut: asal background rang, model nahi chalega
            crop = result[y1:y2, x1:x2]
            if bubble_bounds:
                bg_crop = img[by1:by2, bx1:bx2]
                light = bg_crop[gray[by1:by2, bx1:bx2] > 120]
            else:
                bg_crop = img[y1:y2, x1:x2]
                light = bg_crop[mask == 0]
            colour = (np.median(light.reshape(-1, 3), axis=0)
                      if light.size else np.array([255, 255, 255]))
            crop[mask > 0] = colour.astype(np.uint8)
            result[y1:y2, x1:x2] = crop
        else:
            textured_jobs.append(((x1, y1, x2, y2), mask, bubble_bounds))

    for bounds, mask, bubble_bounds in textured_jobs:
        _inpaint_region(result, bounds, mask, bubble_bounds, settings)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(output_path), result, [cv2.IMWRITE_PNG_COMPRESSION, 1]):
        raise ValueError(f"Cleaned image save nahi hua: {output_path}")
    return output_path
