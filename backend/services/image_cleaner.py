"""Remove original English text from a page image with OpenCV.

For each region that is not preserve_original we build a text mask inside
its bbox (adaptive threshold / dark pixels), drop mask components that
touch the crop border (bubble outlines / art lines, to limit border
damage), then either fill with the bubble background colour (flat white
bubble) or inpaint (screentone / artwork behind text).
"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

try:
    cv2.setNumThreads(2)  # page parallel chalte hain, CPU oversubscribe na ho
except Exception:
    pass


def _norm_to_px(bbox, width, height, pad_frac=0.006):
    x1 = int(bbox[0] / 1000.0 * width)
    y1 = int(bbox[1] / 1000.0 * height)
    x2 = int(bbox[2] / 1000.0 * width)
    y2 = int(bbox[3] / 1000.0 * height)
    pad_x = max(2, int(width * pad_frac))
    pad_y = max(2, int(height * pad_frac))
    x1 = max(0, x1 - pad_x)
    y1 = max(0, y1 - pad_y)
    x2 = min(width, x2 + pad_x)
    y2 = min(height, y2 + pad_y)
    return x1, y1, x2, y2


def _text_mask(crop_gray: np.ndarray) -> np.ndarray:
    """Mask of likely text pixels inside a crop."""
    h, w = crop_gray.shape
    block = max(11, (min(h, w) // 2) | 1)  # odd
    block = min(block, 51)
    adaptive = cv2.adaptiveThreshold(
        crop_gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY_INV, block, 12)
    dark = cv2.inRange(crop_gray, 0, 170)
    mask = cv2.bitwise_and(adaptive, dark)

    # Remove components touching the crop border: those are usually the
    # bubble outline or artwork lines crossing the box, not lettering.
    num, labels = cv2.connectedComponents(mask, connectivity=8)
    if num > 1:
        border_labels = set()
        border_labels.update(np.unique(labels[0, :]).tolist())
        border_labels.update(np.unique(labels[-1, :]).tolist())
        border_labels.update(np.unique(labels[:, 0]).tolist())
        border_labels.update(np.unique(labels[:, -1]).tolist())
        border_labels.discard(0)
        if border_labels:
            remove = np.isin(labels, list(border_labels))
            # Only drop border components that are large / line-like; tiny
            # ones may be punctuation near the edge of a tight bbox.
            for lab in border_labels:
                area = int((labels == lab).sum())
                if area < 0.002 * h * w:
                    remove &= labels != lab
            mask[remove] = 0
    mask = cv2.dilate(mask, np.ones((3, 3), np.uint8), iterations=1)
    return mask


def clean_image(input_path: Path, output_path: Path, regions: list) -> Path:
    img = cv2.imread(str(input_path), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"Page image padh nahi paya: {input_path}")
    height, width = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    full_mask = np.zeros((height, width), dtype=np.uint8)
    fills = []  # (mask_crop, x1, y1, colour) for flat-background bubbles

    for region in regions or []:
        if region.get("preserve_original"):
            continue
        x1, y1, x2, y2 = _norm_to_px(region.get("bbox") or [0, 0, 1000, 1000], width, height)
        if x2 - x1 < 4 or y2 - y1 < 4:
            continue
        crop_gray = gray[y1:y2, x1:x2]
        mask = _text_mask(crop_gray)
        if not mask.any():
            continue
        background = crop_gray[mask == 0]
        flat = background.size > 0 and float(background.std()) < 18 and float(np.median(background)) > 170
        if flat:
            crop = img[y1:y2, x1:x2]
            colour = np.median(crop[mask == 0].reshape(-1, 3), axis=0)
            fills.append((mask, x1, y1, colour))
        else:
            full_mask[y1:y2, x1:x2] = cv2.bitwise_or(full_mask[y1:y2, x1:x2], mask)

    result = img
    if full_mask.any():
        # Inpaint sirf mask wale hisse (union bbox + margin) par — poori
        # badi page par nahi, yehi sabse tez padta hai.
        ys, xs = np.where(full_mask > 0)
        margin = 12
        x1 = max(0, int(xs.min()) - margin)
        x2 = min(width, int(xs.max()) + margin + 1)
        y1 = max(0, int(ys.min()) - margin)
        y2 = min(height, int(ys.max()) + margin + 1)
        crop = cv2.inpaint(img[y1:y2, x1:x2], full_mask[y1:y2, x1:x2], 3, cv2.INPAINT_TELEA)
        result = img.copy()
        result[y1:y2, x1:x2] = crop
    for mask, x1, y1, colour in fills:
        h, w = mask.shape
        crop = result[y1:y1 + h, x1:x1 + w]
        crop[mask > 0] = colour.astype(np.uint8)
        result[y1:y1 + h, x1:x1 + w] = crop

    output_path.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(output_path), result, [cv2.IMWRITE_PNG_COMPRESSION, 1]):
        raise ValueError(f"Cleaned image save nahi hua: {output_path}")
    return output_path
