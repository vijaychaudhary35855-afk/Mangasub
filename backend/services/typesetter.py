"""Typeset Hinglish translations onto the cleaned page with Pillow.

Font: Comic Neue Bold (Google Fonts, SIL OFL 1.1) bundled in
``backend/assets/fonts/`` (license file wahi rakhi hai). App ki purani
default setting "DejaVu Sans" bhi isi par map hoti hai, taaki bina
settings chhue naya font lage; DejaVu Serif / Noto Sans jaan-bujh kar
chune jayein to wahi rahenge. Bundled font na mile to purana system
font (DejaVu) fallback hai.

Fit:
- Oval/gol bubble (dialogue/thought): DIAMOND fit — beech wali line
  sabse lambi, upar-neeche ki line dheere-dheere chhoti, jaise asal
  manga lettering me hota hai. Text block bubble ki chaudai ka ~72%
  aur unchai ka zyada se zyada 75% leta hai (target ~68%), isliye
  border/chehra nahi dhakta.
- Narration box / chaukor bubble: normal (rect) fit, kinaro se pad.
- Shape na mile to dialogue/thought ke liye surakshit diamond fit
  (chaukor me bhi andar hi rahega), baaki ke liye rect fit.
- Font asal akshar unchai (region ``line_height``) se bada kabhi
  nahi, ``font_size_pct`` (70-110) ke baad bhi nahi.
- Na fit ho to font sabse chhote size tak ghat-ta hai; fir bhi na
  fit ho to bubble ke andar jitna aaye utna (… ke saath) likh kar
  ``overflow`` + ``needs_review`` warning flag lag jata hai — text
  bubble se bahar nikal kar drawing nahi dhakta.
- Halka outline/stroke best default ON hai (gehre text par safed,
  halke text par kaala): safed bubble me dikhta nahi, drawing/
  screentone par text padha jata hai. ``text_stroke: false`` ya
  ``stroke_width: 0`` se band, ``stroke_color`` se rang badal sakte
  hain. Stroke ki chaudai fit me gini jati hai.
- Original text ka rang sample ho (``sample_text_color`` asal page
  par, saaf hone se pehle) aur region me ``original_text_color``
  aaye to wahi rang lagega; jaan-bujh kar chuna rang usse upar.
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

# ---------------------------------------------------------------- fonts
_ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"

# Comic Neue ke bundled file (OFL.txt isi folder me hai)
_COMIC_FILES = {
    # (bold, italic) -> file; default weight Bold hai (manga style)
    (True, True): "ComicNeue-BoldItalic.ttf",
    (True, False): "ComicNeue-Bold.ttf",
    (False, True): "ComicNeue-BoldItalic.ttf",
    (False, False): "ComicNeue-Bold.ttf",
}
_COMIC_REGULAR = "ComicNeue-Regular.ttf"

_FONT_DIRS = [
    "/usr/share/fonts/truetype/dejavu",
    "/usr/share/fonts/truetype/noto",
    "/usr/share/fonts",
]

# (regular, bold, italic, bold-italic) candidate file names (purana fallback)
_FONT_CANDIDATES = {
    "DejaVu Sans": ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf",
                    "DejaVuSans-Oblique.ttf", "DejaVuSans-BoldOblique.ttf"),
    "DejaVu Serif": ("DejaVuSerif.ttf", "DejaVuSerif-Bold.ttf",
                     "DejaVuSerif-Italic.ttf", "DejaVuSerif-BoldItalic.ttf"),
    "Noto Sans": ("NotoSans-Regular.ttf", "NotoSans-Bold.ttf",
                  "NotoSans-Italic.ttf", "NotoSans-BoldItalic.ttf"),
}

# Ye family naam Comic Neue par map hote hain: khaali/default, khud
# Comic Neue, app ki purani default "DejaVu Sans", aur koi bhi ajnabee
# naam (pehle DejaVu par girta tha, ab manga font par girega).
_COMIC_ALIASES = {"", "comic neue", "comicneue", "dejavu sans", "default"}


def comic_font_path(bold: bool = True, italic: bool = False):
    """Bundled Comic Neue file ka path, na mile to None."""
    p = _ASSETS_DIR / _COMIC_FILES[(bool(bold), bool(italic))]
    if p.exists():
        return str(p)
    p = _ASSETS_DIR / _COMIC_REGULAR
    return str(p) if p.exists() else None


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


def _font_paths(family: str, bold: bool, italic: bool):
    """Try karne wale font path, pasand ke kram me."""
    fam = str(family or "").strip()
    paths = []
    if fam.lower() in _COMIC_ALIASES or fam not in _FONT_CANDIDATES:
        comic = comic_font_path(bold=True, italic=italic)
        if comic:
            paths.append(comic)
        names = _FONT_CANDIDATES["DejaVu Sans"]
    else:
        names = _FONT_CANDIDATES[fam]
    idx = (2 if italic else 0) + (1 if bold else 0)
    for candidate in (names[idx], names[1] if bold else names[0], names[0]):
        path = _find_font_file(candidate)
        if path and path not in paths:
            paths.append(path)
    if not paths:  # system font bhi na mile to bundled hi sahi
        comic = comic_font_path(bold=True, italic=italic)
        if comic:
            paths.append(comic)
    return paths


def load_font(family: str, size: int, bold: bool = False, italic: bool = False):
    for path in _font_paths(family, bold, italic):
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


def _is_hex_color(value) -> bool:
    v = str(value or "").strip().lstrip("#")
    return len(v) in (3, 6) and all(c in "0123456789abcdefABCDEF" for c in v)


def _to_hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(c))) for c in rgb)


def sample_text_color(image, bbox_px):
    """Asal (saaf hone se pehle wale) page se original text ka rang.

    ``image``: PIL Image ya path. ``bbox_px``: text box pixel me
    [x1, y1, x2, y2]. Background se sabse alag rang wale pixel ka
    beech wala rang hex me deta hai; pakka sample na mile to None.
    Pipeline saaf karne se pehle ye chala kar region me
    ``original_text_color`` rakh de, typesetter wahi rang lagayega.
    """
    try:
        img = Image.open(image).convert("RGB") if isinstance(
            image, (str, Path)) else image.convert("RGB")
        x1, y1, x2, y2 = [int(v) for v in bbox_px]
        crop = img.crop((max(0, x1), max(0, y1),
                         min(img.width, x2), min(img.height, y2)))
        if crop.width < 4 or crop.height < 4:
            return None
        crop.thumbnail((220, 220))
        pixels = list(crop.getdata())
        # background = beech wala rang (bubble/box ka rang, text kam hota hai)
        bg = tuple(sorted(p[c] for p in pixels)[len(pixels) // 2]
                   for c in range(3))
        far = [p for p in pixels
               if sum((p[c] - bg[c]) ** 2 for c in range(3)) ** 0.5 > 90]
        if len(far) < max(20, len(pixels) * 0.003):
            return None
        # kinare ke halke pixel chhod kar asal akshar ke rang lo
        far.sort(key=lambda p: -sum((p[c] - bg[c]) ** 2 for c in range(3)))
        core = far[:max(10, int(len(far) * 0.4))]
        return _to_hex(tuple(sorted(p[c] for p in core)[len(core) // 2]
                             for c in range(3)))
    except Exception:
        return None


def _resolve_text_color(region: dict, settings: dict) -> str:
    """Rang ka kram: region ka chuna rang > original sampled rang
    (default kaale se upar) > setting ka rang > best default."""
    if _is_hex_color(region.get("text_color")):
        return str(region["text_color"])
    sampled = next((region[k] for k in ("original_text_color",
                                         "sampled_color", "original_color")
                    if _is_hex_color(region.get(k))), None)
    setting = str(settings.get("text_color") or "#111111").strip()
    if setting.lower() in ("auto", "original", "sample"):
        return sampled or "#111111"
    if sampled and setting.lower() in ("#111111", "#111"):
        return sampled  # best default tha, original rang jeetega
    return setting if _is_hex_color(setting) else "#111111"


def _stroke_width_for(size: int, stroke) -> int:
    """stroke: True = halka auto, False/0 = band, number = utne px."""
    if stroke is True:
        return max(1, min(3, round(size / 18)))
    if isinstance(stroke, (int, float)) and not isinstance(stroke, bool):
        return max(0, min(6, int(stroke)))
    return 0


def _stroke_setting(region: dict, settings: dict):
    if region.get("stroke_width") is not None:
        return region["stroke_width"]
    if region.get("text_stroke") is not None:
        return region["text_stroke"]
    if settings.get("stroke_width") is not None:
        return settings["stroke_width"]
    return settings.get("text_stroke", True)


def _resolve_stroke_color(region: dict, settings: dict, text_rgb):
    chosen = region.get("stroke_color") or settings.get("stroke_color")
    if _is_hex_color(chosen):
        return _parse_color(chosen)
    # auto: gehre text par safed outline, halke par kaala
    lum = 0.299 * text_rgb[0] + 0.587 * text_rgb[1] + 0.114 * text_rgb[2]
    return (255, 255, 255) if lum < 140 else (0, 0, 0)


# ---------------------------------------------------------------- shape
_OVAL_SHAPES = {"ellipse", "oval", "circle", "round", "speech_bubble",
                "thought_bubble"}
_RECT_SHAPES = {"rect", "rectangle", "box", "narration_box", "square"}


def is_oval_region(region: dict) -> bool:
    """Oval bubble hai to True (diamond fit), chaukor hai to False.

    Narration/sign hamesha chaukor maane jate hain. Shape gayab/ajnabee
    ho to dialogue/thought ke liye surakshit diamond fit (chaukor box
    me bhi text andar hi rahega, kone khaali rahenge bas).
    """
    rtype = str(region.get("region_type") or region.get("type") or "").lower()
    if rtype in ("narration", "narration_box", "sign", "sfx"):
        return False
    shape = str(region.get("bubble_shape") or "").strip().lower()
    if shape in _OVAL_SHAPES:
        return True
    if shape in _RECT_SHAPES:
        return False
    return rtype in ("dialogue", "thought", "speech_bubble", "thought_bubble", "")


# ---------------------------------------------------------------- wrap
def _wrap(draw, text: str, font, max_width: float):
    """Normal greedy wrap (rect fit ke liye)."""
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


def _line_height(font) -> float:
    ascent, descent = font.getmetrics() if hasattr(font, "getmetrics") else (10, 3)
    return (ascent + descent) * 1.05


def _block_size(draw, lines, font):
    line_h = _line_height(font)
    width = max((draw.textlength(l, font=font) for l in lines), default=0)
    return width, line_h * len(lines), line_h


# Diamond hisse: block chaudai ka ~72%, unchai target ~68% (max 75%)
_DIAMOND_WIDTH_FRAC = 0.72
_DIAMOND_HEIGHT_TARGET = 0.68
_DIAMOND_HEIGHT_MAX = 0.75


def diamond_factors(n: int):
    """Har line ki chaudai ka hissa: beech me 1.0, kinaro par ~0.70."""
    if n <= 1:
        return [1.0]
    if n == 2:
        return [0.92, 0.92]
    mid = (n - 1) / 2.0
    return [1.0 - 0.30 * (abs(i - mid) / mid) for i in range(n)]


def _allowed_widths(n: int, bubble_w: float, bubble_h: float, line_h: float):
    """Diamond ki har line ko mili zyada-se-zyada chaudai (px).

    Diamond factor ke saath oval ki asal chord bhi dekhi jati hai:
    line ke upar-neeche kinare par oval jitna chauda hai, usse zyada
    chaudai kabhi nahi milti — border se doori pakki rehti hai.
    """
    factors = diamond_factors(n)
    allowed = []
    for i in range(n):
        dy = abs(i - (n - 1) / 2.0) * line_h + line_h / 2.0
        t = min(1.0, dy / max(1.0, bubble_h / 2.0))
        chord = (1.0 - t * t) ** 0.5  # oval ki chaudai ka hissa
        # diamond hissa, par oval ki asal chaudai se border-margin kam
        allowed.append(bubble_w * min(_DIAMOND_WIDTH_FRAC * factors[i],
                                      max(0.10, chord - 0.08)))
    return allowed


def _wrap_diamond(draw, text: str, font, allowed):
    """Shabdon ko diamond ki line-chaudaiyon me baanto (DP, balanced).

    Har line apni allowed chaudai ke jitna paas bhare, utna achha —
    beech wali line lambi, upar-neeche wali chhoti apne aap banti hai.
    Na baant paye to None.
    """
    words = str(text).replace("\n", " ").split()
    n = len(allowed)
    if not words or n < 1 or n > len(words):
        return None
    # Diamond ka lakshya aakar: har line ki chaudai factor ke hisaab se
    # (beech lambi, kinare chhoti), kul text ki chaudai ke anupaat me.
    factors = diamond_factors(n)
    total_w = draw.textlength(" ".join(words), font=font)
    mean_factor = sum(factors) / n
    targets = [total_w / n * f / mean_factor for f in factors]
    # width[i][j] = words[i:j] ek line me
    width = [[0.0] * (len(words) + 1) for _ in range(len(words))]
    for i in range(len(words)):
        for j in range(i + 1, len(words) + 1):
            width[i][j] = draw.textlength(" ".join(words[i:j]), font=font)

    def score(widths):
        """Diamond aakar ka score (kam = behtar)."""
        if any(w > a for w, a in zip(widths, allowed)):
            return float("inf")
        total = 0.0
        for line, (w, cap) in enumerate(zip(widths, allowed)):
            weight = 0.8 if line in (0, n - 1) and n > 2 else 1.2
            total += weight * ((cap - w) / cap) ** 2
            total += 1.5 * ((w - targets[line]) / max(1.0, targets[line])) ** 2
        # aakar pakka: beech tak chaudai badhe, fir ghate
        widest = max(widths) or 1.0
        for i in range(n - 1):
            if factors[i] < factors[i + 1] and widths[i] > widths[i + 1]:
                total += 4.0 * ((widths[i] - widths[i + 1]) / widest) ** 2
            if factors[i] > factors[i + 1] and widths[i] < widths[i + 1]:
                total += 4.0 * ((widths[i + 1] - widths[i]) / widest) ** 2
        return total

    # Chhote text me saare baant gin kar sabse achha diamond chuno;
    # bade text me neeche wala DP wahi kaam tez karta hai.
    from itertools import combinations
    from math import comb
    if n == 1:
        return [words[0]] if len(words) == 1 and width[0][1] <= allowed[0] else (
            [" ".join(words)] if width[0][len(words)] <= allowed[0] else None)
    if comb(len(words) - 1, n - 1) <= 30000:
        best = None
        for cuts in combinations(range(1, len(words)), n - 1):
            bounds = (0,) + cuts + (len(words),)
            widths = [width[bounds[i]][bounds[i + 1]] for i in range(n)]
            s = score(widths)
            if best is None or s < best[0]:
                best = (s, bounds)
        if best is None or best[0] == float("inf"):
            return None
        bounds = best[1]
        return [" ".join(words[bounds[i]:bounds[i + 1]]) for i in range(n)]
    inf = float("inf")
    # dp[line][word] = kam se kam penalty
    dp = [[inf] * (len(words) + 1) for _ in range(n + 1)]
    back = [[None] * (len(words) + 1) for _ in range(n + 1)]
    dp[0][0] = 0.0
    for line in range(n):
        cap = allowed[line]
        # kinare wali line ka khaali rehna beech wali se kam bura hai
        weight = 0.8 if line in (0, n - 1) and n > 2 else 1.2
        for start in range(len(words)):
            if dp[line][start] == inf:
                continue
            for end in range(start + 1, len(words) + 1):
                w = width[start][end]
                if w > cap:
                    break
                penalty = weight * ((cap - w) / cap) ** 2 \
                    + 1.5 * ((w - targets[line]) / max(1.0, targets[line])) ** 2
                if dp[line][start] + penalty < dp[line + 1][end]:
                    dp[line + 1][end] = dp[line][start] + penalty
                    back[line + 1][end] = start
    if dp[n][len(words)] == inf:
        return None
    lines, end = [], len(words)
    for line in range(n, 0, -1):
        start = back[line][end]
        lines.append(" ".join(words[start:end]))
        end = start
    return lines[::-1]


def _layout_at_size(draw, text, family, bold, italic, size,
                    bubble_w, bubble_h, oval, stroke=True):
    """Is font size par fit hone wala layout, warna None.

    Return: (font, lines, line_h, stroke_width) — stroke ki chaudai
    allowed jagah se ghata kar gini jati hai.
    """
    font = load_font(family, size, bold, italic)
    line_h = _line_height(font)
    sw = _stroke_width_for(size, stroke)
    if oval:
        max_n = int((_DIAMOND_HEIGHT_MAX * bubble_h) // line_h)
        words = len(str(text).split())
        best = None
        for n in range(1, min(max_n, words) + 1):
            allowed = [a - 2 * sw for a in
                       _allowed_widths(n, bubble_w, bubble_h, line_h)]
            lines = _wrap_diamond(draw, text, font, allowed)
            if lines is None:
                continue
            fills = [draw.textlength(l, font=font) / a
                     for l, a in zip(lines, allowed)]
            avg_fill = sum(fills) / len(fills)
            # unchai ~68% ke paas + line achhi bhari hui: dono ka mel
            score = abs(n * line_h / bubble_h - _DIAMOND_HEIGHT_TARGET) \
                + 0.35 * (1.0 - avg_fill)
            if best is None or score < best[0]:
                best = (score, lines)
        if best is None:
            return None
        return font, best[1], line_h, sw
    # chaukor: kinaro se pad, normal wrap
    box_w = bubble_w - 2 * max(4.0, bubble_w * 0.06) - 2 * sw
    box_h = bubble_h - 2 * max(4.0, bubble_h * 0.07)
    lines = _wrap(draw, text, font, box_w)
    w, h, _ = _block_size(draw, lines, font)
    if w <= box_w and h <= box_h:
        return font, lines, line_h, sw
    return None


def _overflow_layout(draw, text, family, bold, italic, size,
                     bubble_w, bubble_h, oval, stroke=True):
    """Sabse chhote font par bhi na fit ho: bubble ke andar jitna aaye
    utna hi likho (aakhri line par …), bahar kabhi nahi."""
    font = load_font(family, size, bold, italic)
    line_h = _line_height(font)
    sw = _stroke_width_for(size, stroke)
    if oval:
        max_n = max(1, int((_DIAMOND_HEIGHT_MAX * bubble_h) // line_h))
        allowed = [a - 2 * sw for a in
                   _allowed_widths(max_n, bubble_w, bubble_h, line_h)]
    else:
        box_w = bubble_w - 2 * max(4.0, bubble_w * 0.06) - 2 * sw
        box_h = bubble_h - 2 * max(4.0, bubble_h * 0.07)
        max_n = max(1, int(box_h // line_h))
        allowed = [box_w] * max_n
    words = str(text).replace("\n", " ").split()
    lines, i = [], 0
    for cap in allowed:
        if i >= len(words):
            break
        line = words[i]
        i += 1
        while i < len(words) and draw.textlength(line + " " + words[i], font=font) <= cap:
            line += " " + words[i]
            i += 1
        # ek akela shabd bhi zyada lamba ho to kaat kar … lagao
        while line and draw.textlength(line + "…", font=font) > cap and len(line) > 1:
            line = line[:-1]
        lines.append(line)
    if i < len(words) and lines:
        last = lines[-1]
        while last and draw.textlength(last + "…", font=font) > allowed[len(lines) - 1] \
                and len(last) > 1:
            last = last[:-1]
        lines[-1] = last + "…"
    return font, lines or [""], line_h, sw


def fit_text(draw, text, family="Comic Neue", bold=False, italic=False,
             bubble_w=400.0, bubble_h=200.0, oval=True, pct=100.0,
             cap_px=None, stroke=True):
    """Bubble me fit hone wala sabse bada font + lines.

    cap_px = asal akshar unchai (line_height, px me). Font isse bada
    kabhi nahi hoga. stroke: True halka auto outline (best default),
    False band, number utne px. Return dict: font, size, lines,
    line_widths, line_h, overflow, stroke_width.
    """
    min_size = 8
    if cap_px:
        cap = max(6, int(cap_px))  # asal akshar se bada kabhi nahi
        min_size = min(min_size, cap)
    elif oval:
        cap = max(10, int(bubble_h * 0.38))
    else:
        cap = max(10, int(bubble_h * 0.55))
    cap = max(min_size, cap)

    best = None
    lo, hi = min_size, cap
    while lo <= hi:
        mid = (lo + hi) // 2
        layout = _layout_at_size(draw, text, family, bold, italic, mid,
                                 bubble_w, bubble_h, oval, stroke)
        if layout is not None:
            best = (mid, layout)
            lo = mid + 1
        else:
            hi = mid - 1
    if best is None:
        font, lines, line_h, sw = _overflow_layout(
            draw, text, family, bold, italic, min_size, bubble_w, bubble_h,
            oval, stroke)
        return {"font": font, "size": min_size, "lines": lines,
                "line_widths": [draw.textlength(l, font=font) for l in lines],
                "line_h": line_h, "overflow": True, "stroke_width": sw}

    size, (font, lines, line_h, sw) = best
    overflow = False
    scaled = int(round(size * (float(pct) / 100.0)))
    scaled = max(min_size, min(cap, scaled))
    if scaled != size:
        layout = _layout_at_size(draw, text, family, bold, italic, scaled,
                                 bubble_w, bubble_h, oval, stroke)
        if layout is not None:
            size, (font, lines, line_h, sw) = scaled, layout
        elif scaled > size:
            overflow = True  # pct ne bubble se bahar dhakela, fitted size rakha
    return {"font": font, "size": size, "lines": lines,
            "line_widths": [draw.textlength(l, font=font) for l in lines],
            "line_h": line_h, "overflow": overflow, "stroke_width": sw}


def _fit(draw, text, family, bold, italic, box_w, box_h, pct, cap_px=None,
         oval=False):
    """Purana signature (compat): (font, lines, overflow)."""
    result = fit_text(draw, text, family, bold, italic, box_w, box_h,
                      oval=oval, pct=pct, cap_px=cap_px)
    return result["font"], result["lines"], result["overflow"]


# Best default: Kua ko kuch set na karna pade. Setting gayab/purani
# default ho to bhi yahi lagega; jaan-bujh kar badli setting ka
# samman rahega. (Gemini key/model se iska koi lena-dena nahi.)
BEST_DEFAULTS = {"font_family": "Comic Neue", "font_size_pct": 100,
                 "alignment": "center", "text_color": "#111111",
                 "text_stroke": True, "stroke_color": "auto"}


def typeset_image(cleaned_path: Path, output_path: Path, regions: list, settings: dict) -> list:
    """Draw translations; returns regions with updated overflow flags."""
    settings = {**BEST_DEFAULTS, **{k: v for k, v in (settings or {}).items()
                                    if v not in (None, "")}}
    img = Image.open(cleaned_path).convert("RGB")
    width, height = img.size
    draw = ImageDraw.Draw(img)
    family = settings["font_family"]

    for region in regions or []:
        region["overflow"] = False
        region.pop("typeset_warning", None)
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
        bubble_w = max(10.0, x2 - x1)
        bubble_h = max(10.0, y2 - y1)
        oval = is_oval_region(region)
        pct = region.get("font_size_pct") or settings.get("font_size_pct", 100)
        pct = max(70.0, min(110.0, float(pct)))
        cap_px = float(region.get("line_height") or 0) / 1000.0 * height or None
        color_hex = _resolve_text_color(region, settings)
        color = _parse_color(color_hex)
        result = fit_text(draw, text, family, bool(region.get("bold")),
                          bool(region.get("italic")), bubble_w, bubble_h,
                          oval=oval, pct=pct, cap_px=cap_px,
                          stroke=_stroke_setting(region, settings))
        region["overflow"] = bool(result["overflow"])
        region["typeset_font_size"] = result["size"]
        region["typeset_shape"] = "ellipse" if oval else "rect"
        region["typeset_text_color"] = color_hex
        region["typeset_stroke_width"] = result["stroke_width"]
        if result["overflow"]:
            region["needs_review"] = True
            region["typeset_warning"] = "overflow: text bubble me fit nahi hua"
        font, lines, line_h = result["font"], result["lines"], result["line_h"]
        block_h = line_h * len(lines)
        start_y = y1 + max(0.0, (bubble_h - block_h) / 2.0)
        # diamond hamesha beech me; chaukor me alignment ka samman
        alignment = "center" if oval else (
            region.get("alignment") or settings.get("alignment", "center"))
        for i, line in enumerate(lines):
            line_w = draw.textlength(line, font=font)
            if alignment == "left":
                lx = x1 + max(4.0, bubble_w * 0.06)
            elif alignment == "right":
                lx = x2 - max(4.0, bubble_w * 0.06) - line_w
            else:
                lx = x1 + (bubble_w - line_w) / 2.0
            draw.text((lx, start_y + i * line_h), line, font=font, fill=color,
                      stroke_width=result["stroke_width"],
                      stroke_fill=_resolve_stroke_color(region, settings, color)
                      if result["stroke_width"] else None)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(output_path), "PNG", compress_level=1)
    return regions
