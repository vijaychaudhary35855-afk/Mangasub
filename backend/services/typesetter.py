"""Typeset Hinglish translations onto the cleaned page with Pillow.

Text is wrapped inside each region's bubble_bbox; font size is found by
binary search so the block fits. font_size_pct (70-110, per region or from
settings) scales the fitted size. If even the smallest size does not fit,
the region's overflow flag is set and text is drawn at minimum size.
"""
from __future__ import annotations

import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

_FONT_DIRS = [
    "/usr/share/fonts/truetype/dejavu",
    "/usr/share/fonts/truetype/noto",
    "/usr/share/fonts",
]

# (regular, bold, italic, bold-italic) candidate file names
_FONT_CANDIDATES = {
    "DejaVu Sans": ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf",
                    "DejaVuSans-Oblique.ttf", "DejaVuSans-BoldOblique.ttf"),
    "DejaVu Serif": ("DejaVuSerif.ttf", "DejaVuSerif-Bold.ttf",
                     "DejaVuSerif-Italic.ttf", "DejaVuSerif-BoldItalic.ttf"),
    "Noto Sans": ("NotoSans-Regular.ttf", "NotoSans-Bold.ttf",
                  "NotoSans-Italic.ttf", "NotoSans-BoldItalic.ttf"),
}


def _find_font_file(name: str):
    for d in _FONT_DIRS:
        p = Path(d) / name
        if p.exists():
            return str(p)
    for d in _FONT_DIRS:
        if Path(d).exists():
            for p in Path(d).rglob(name):
                return str(p)
    return None


def load_font(family: str, size: int, bold: bool = False, italic: bool = False):
    names = _FONT_CANDIDATES.get(family) or _FONT_CANDIDATES["DejaVu Sans"]
    idx = (2 if italic else 0) + (1 if bold else 0)
    # try exact variant, then bold/regular fallbacks
    for candidate in (names[idx], names[1] if bold else names[0], names[0]):
        path = _find_font_file(candidate)
        if path:
            try:
                return ImageFont.truetype(path, max(6, int(size)))
            except Exception:
                continue
    return ImageFont.load_default()


def _parse_color(value: str):
    v = str(value or "#111111").strip().lstrip("#")
    try:
        if len(v) == 6:
            return tuple(int(v[i:i + 2], 16) for i in (0, 2, 4))
        if len(v) == 3:
            return tuple(int(c * 2, 16) for c in v)
    except Exception:
        pass
    return (17, 17, 17)


def _wrap(draw, text: str, font, max_width: float):
    lines = []
    for paragraph in str(text).split("\n"):
        words = paragraph.split()
        if not words:
            lines.append("")
            continue
        line = words[0]
        for word in words[1:]:
            trial = line + " " + word
            if draw.textlength(trial, font=font) <= max_width:
                line = trial
            else:
                lines.append(line)
                line = word
        lines.append(line)
    return lines


def _block_size(draw, lines, font):
    ascent, descent = font.getmetrics() if hasattr(font, "getmetrics") else (10, 3)
    line_h = (ascent + descent) * 1.15
    width = max((draw.textlength(l, font=font) for l in lines), default=0)
    return width, line_h * len(lines), line_h


def _fit(draw, text, family, bold, italic, box_w, box_h, pct, cap_px=None):
    """Bubble me fit hone wala sabse bada font, par asal akshar se bada nahi.

    cap_px = original line_height. Isi cap ki wajah se text dev-size bankar
    bubble se bahar nahi nikalta (purani sabse badi dikkat).
    """
    min_size = 8
    max_size = max(10, int(box_h))
    if cap_px:
        max_size = min(max_size, max(min_size, int(cap_px * 1.12)))
    best = None
    lo, hi = min_size, max_size
    while lo <= hi:
        mid = (lo + hi) // 2
        font = load_font(family, mid, bold, italic)
        lines = _wrap(draw, text, font, box_w)
        w, h, _ = _block_size(draw, lines, font)
        if w <= box_w and h <= box_h:
            best = (mid, font, lines)
            lo = mid + 1
        else:
            hi = mid - 1
    if best is None:
        font = load_font(family, min_size, bold, italic)
        lines = _wrap(draw, text, font, box_w)
        return font, lines, True
    size, font, lines = best
    scaled = int(round(size * (pct / 100.0)))
    scaled = max(min_size, scaled)
    if scaled != size:
        font = load_font(family, scaled, bold, italic)
        lines = _wrap(draw, text, font, box_w)
        w, h, _ = _block_size(draw, lines, font)
        if w > box_w or h > box_h:
            # pct pushed it out of the bubble: keep fitted size, flag overflow
            return load_font(family, size, bold, italic), _wrap(
                draw, text, load_font(family, size, bold, italic), box_w), scaled > size
    return font, lines, False


def typeset_image(cleaned_path: Path, output_path: Path, regions: list, settings: dict) -> list:
    """Draw translations; returns regions with updated overflow flags."""
    img = Image.open(cleaned_path).convert("RGB")
    width, height = img.size
    draw = ImageDraw.Draw(img)
    family = settings.get("font_family", "DejaVu Sans")
    color = _parse_color(settings.get("text_color", "#111111"))

    for region in regions or []:
        region["overflow"] = False
        if region.get("preserve_original"):
            continue
        text = (region.get("translation") or "").strip()
        if not text:
            continue
        bbox = region.get("bubble_bbox") or region.get("bbox") or [0, 0, 1000, 1000]
        x1 = bbox[0] / 1000.0 * width
        y1 = bbox[1] / 1000.0 * height
        x2 = bbox[2] / 1000.0 * width
        y2 = bbox[3] / 1000.0 * height
        # inset: oval bubble ke kone khaali hote hain, wahan text na jaye
        if region.get("bubble_shape") == "ellipse":
            pad_x = max(6.0, (x2 - x1) * 0.14)
            pad_y = max(6.0, (y2 - y1) * 0.13)
        else:
            pad_x = max(4.0, (x2 - x1) * 0.05)
            pad_y = max(4.0, (y2 - y1) * 0.06)
        box_w = max(10.0, (x2 - x1) - 2 * pad_x)
        box_h = max(10.0, (y2 - y1) - 2 * pad_y)
        pct = region.get("font_size_pct") or settings.get("font_size_pct", 100)
        pct = max(70.0, min(110.0, float(pct)))
        cap_px = float(region.get("line_height") or 0) / 1000.0 * height or None
        font, lines, overflow = _fit(
            draw, text, family, bool(region.get("bold")), bool(region.get("italic")),
            box_w, box_h, pct, cap_px=cap_px)
        region["overflow"] = bool(overflow)
        if overflow:
            region["needs_review"] = True
        _, block_h, line_h = _block_size(draw, lines, font)
        start_y = y1 + pad_y + max(0.0, (box_h - block_h) / 2.0)
        alignment = region.get("alignment") or settings.get("alignment", "center")
        for i, line in enumerate(lines):
            line_w = draw.textlength(line, font=font)
            if alignment == "left":
                lx = x1 + pad_x
            elif alignment == "right":
                lx = x2 - pad_x - line_w
            else:
                lx = x1 + (x2 - x1 - line_w) / 2.0
            draw.text((lx, start_y + i * line_h), line, font=font, fill=color)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(output_path), "PNG", compress_level=1)
    return regions
