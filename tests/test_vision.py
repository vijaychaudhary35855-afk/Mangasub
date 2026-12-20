"""Vision model tests: bubble detector + MI-GAN inpaint + fallback.

Network/Gemini bilkul nahi: model wale hisse nakli (monkeypatch) hain,
asli model download/inference yahan nahi chalta.
Run: .venv/bin/python -m pytest tests/test_vision.py -q
"""
import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="mangasub-vision-test-")
os.environ.setdefault("MANGASUB_STORAGE", _TMP)
os.environ["MANGASUB_MODEL_DIR"] = str(Path(_TMP) / "models")

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import pytest  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from services import bubble_detector, image_cleaner, inpaint_model, panel_safe  # noqa: E402

W, H = 800, 1100


def _font(size, bold=False):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    return ImageFont.truetype(f"/usr/share/fonts/truetype/dejavu/{name}", size)


def make_page(path: Path, bubble_fill=(255, 255, 255)):
    """Panel border + screentone + oval bubble + SFX wali nakli page."""
    img = Image.new("RGB", (W, H), (245, 245, 245))
    d = ImageDraw.Draw(img)
    d.rectangle([30, 30, 770, 600], outline=(0, 0, 0), width=6)
    d.rectangle([30, 640, 770, 1070], outline=(0, 0, 0), width=6)
    for y in range(55, 590, 24):  # screentone dots
        for x in range(55, 760, 24):
            d.ellipse([x, y, x + 5, y + 5], fill=(185, 185, 185))
    d.ellipse([90, 80, 560, 330], outline=(0, 0, 0), width=5, fill=bubble_fill)
    d.text((325, 175), "What are you", font=_font(40, True),
           fill=(0, 0, 0), anchor="mm")
    d.text((325, 230), "doing here?!", font=_font(40, True),
           fill=(0, 0, 0), anchor="mm")
    # drawing par khula SFX (neeche panel, line wala mahaul)
    for i in range(10):
        d.line([50, 680 + i * 38, 750, 665 + i * 38], fill=(165, 165, 165), width=2)
    d.text((400, 870), "BOOM!", font=_font(84, True), fill=(0, 0, 0), anchor="mm")
    img.save(path)
    return path


def dialogue_region():
    return {
        "id": "r1", "original_text": "What are you doing here?!",
        "translation": "Tum yahan kya kar rahe ho?!", "region_type": "dialogue",
        "bbox": [190, 130, 620, 245], "bubble_bbox": [40, 40, 950, 520],
        "preserve_original": False, "line_height": 40,
    }


def sfx_region():
    return {
        "id": "r2", "original_text": "BOOM!", "translation": "BOOM!",
        "region_type": "sfx", "bbox": [300, 745, 700, 845],
        "bubble_bbox": [300, 745, 700, 845],
        "preserve_original": False, "line_height": 70,
    }


@pytest.fixture()
def page(tmp_path):
    return make_page(tmp_path / "page.png")


# ---------------------------------------------------------------- defaults
def test_models_default_on(monkeypatch):
    monkeypatch.delenv("MANGASUB_BUBBLE_DETECTOR", raising=False)
    monkeypatch.delenv("MANGASUB_INPAINT_MODEL", raising=False)
    assert bubble_detector.enabled({}) is True
    assert bubble_detector.enabled(None) is True
    assert inpaint_model.enabled({}) is True
    assert inpaint_model.enabled(None) is True
    monkeypatch.setenv("MANGASUB_BUBBLE_DETECTOR", "0")
    monkeypatch.setenv("MANGASUB_INPAINT_MODEL", "0")
    assert bubble_detector.enabled({}) is False
    assert inpaint_model.enabled({}) is False


def test_ram_guard_blocks_when_no_memory(monkeypatch):
    monkeypatch.delenv("MANGASUB_FORCE_MODELS", raising=False)
    assert bubble_detector.enough_ram(10 ** 9) is False
    monkeypatch.setenv("MANGASUB_FORCE_MODELS", "1")
    assert bubble_detector.enough_ram(10 ** 9) is True


def test_download_fail_returns_none(tmp_path, monkeypatch):
    monkeypatch.setenv("MANGASUB_MODEL_DIR", str(tmp_path))
    got = bubble_detector.download_model(
        "https://example.invalid/model.onnx", "nope.onnx", 123, "0" * 64)
    assert got is None
    assert not list(tmp_path.glob("*.part"))  # aadhi file nahi bachi


# ---------------------------------------------------------------- detector
def test_detector_fail_falls_back_to_contour(page, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("model gaya")
    monkeypatch.setattr(panel_safe.bubble_detector, "detect", boom)
    regions = panel_safe.refine_regions(page, [dialogue_region()], {})
    region = regions[0]
    assert region["safe_clean"] is True
    bx = region["bubble_bbox"]  # contour wali asal bubble seema
    assert 80 < bx[0] < 170 and 60 < bx[1] < 120
    assert 620 < bx[2] < 760 and 260 < bx[3] < 340


def test_detector_empty_falls_back_to_contour(page, monkeypatch):
    monkeypatch.setattr(panel_safe.bubble_detector, "detect",
                        lambda *a, **k: [])
    regions = panel_safe.refine_regions(page, [dialogue_region()], {})
    assert regions[0]["safe_clean"] is True
    assert regions[0]["bubble_bbox"][2] < 800  # poora panel nahi


def test_detector_bubble_box_used(page, monkeypatch):
    fake = [
        {"label": "bubble", "score": 0.96, "bbox": [112, 72, 700, 300]},
        {"label": "text_bubble", "score": 0.9, "bbox": [230, 140, 585, 235]},
    ]
    monkeypatch.setattr(panel_safe.bubble_detector, "detect",
                        lambda *a, **k: fake)
    regions = panel_safe.refine_regions(page, [dialogue_region()], {})
    region = regions[0]
    assert region["detector_label"] == "bubble"
    assert region["safe_clean"] is True
    assert region["bubble_bbox"][2] <= 700
    assert region["bubble_bbox"][0] >= 100


def test_text_free_sfx_preserved_by_default(page, monkeypatch):
    fake = [{"label": "text_free", "score": 0.87, "bbox": [290, 740, 710, 850]}]
    monkeypatch.setattr(panel_safe.bubble_detector, "detect",
                        lambda *a, **k: fake)
    regions = panel_safe.refine_regions(
        page, [sfx_region()], {"preserve_sfx": True, "translate_sfx": False})
    region = regions[0]
    assert region["preserve_original"] is True
    assert region["safe_clean"] is False
    assert region["detector_label"] == "text_free"


# ---------------------------------------------------------------- cleaner
def test_flat_bubble_solid_fill_uses_bg_colour(tmp_path):
    src = make_page(tmp_path / "page.png", bubble_fill=(240, 228, 196))
    region = dialogue_region()
    region["bubble_bbox"] = [112, 72, 700, 300]
    region["bubble_shape"] = "ellipse"
    region["safe_clean"] = True
    out = image_cleaner.clean_image(src, tmp_path / "cleaned.png", [region])
    cleaned = cv2.imread(str(out))
    # text wali jagah ab bubble ke rang ki hai, safed dabba nahi
    patch = cleaned[160:250, 200:460]
    median = np.median(patch.reshape(-1, 3), axis=0)  # BGR
    assert abs(int(median[2]) - 240) < 12
    assert abs(int(median[0]) - 196) < 12
    dark = (cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY) < 90).mean()
    assert dark < 0.01  # akshar mit gaye
    # panel border salamat
    assert (cleaned[30, 400] < 60).all()


def test_inpaint_fail_falls_back_to_opencv(page, tmp_path, monkeypatch):
    monkeypatch.setattr(image_cleaner.inpaint_model, "inpaint_crop",
                        lambda *a, **k: None)
    # screentone par dialogue text (textured, bubble nahi)
    region = {
        "id": "r3", "original_text": "What are you", "translation": "Kya",
        "region_type": "dialogue", "bbox": [190, 130, 620, 185],
        "bubble_bbox": [180, 120, 630, 200], "bubble_shape": "rect",
        "preserve_original": False, "safe_clean": True, "line_height": 40,
    }
    # bubble ke andar screentone rakho: page ko aise badlo ki text ke
    # peeche dots hon (bubble safed hata kar) — seedha naya page banao
    img = Image.open(page)
    d = ImageDraw.Draw(img)
    d.rectangle([140, 125, 510, 215], fill=(245, 245, 245))
    for y in range(130, 215, 18):
        for x in range(145, 505, 18):
            d.ellipse([x, y, x + 6, y + 6], fill=(150, 150, 150))
    d.text((325, 172), "What are you", font=_font(40, True),
           fill=(0, 0, 0), anchor="mm")
    src = tmp_path / "tone.png"
    img.save(src)
    out = image_cleaner.clean_image(src, tmp_path / "cleaned.png", [region])
    cleaned = cv2.imread(str(out))
    original = cv2.imread(str(src))
    patch = cleaned[140:205, 180:470]
    dark = (cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY) < 90).mean()
    assert dark < 0.02  # OpenCV fallback se akshar mite
    # panel border aur door ki drawing bilkul waisi ki waisi
    assert np.array_equal(cleaned[30, 400], original[30, 400])
    assert np.array_equal(cleaned[870, 400], original[870, 400])


def test_model_pixels_stay_inside_mask(page, tmp_path, monkeypatch):
    """Model poora crop laal kar de tab bhi mask ke bahar kuch na badle."""
    def red_crop(crop, mask, settings=None):
        return np.full_like(crop, (0, 0, 255))
    monkeypatch.setattr(image_cleaner.inpaint_model, "inpaint_crop", red_crop)
    # BOOM ke peeche ghana screentone taaki jagah textured mani jaye
    img = Image.open(page)
    d = ImageDraw.Draw(img)
    for y in range(800, 960, 16):
        for x in range(230, 580, 16):
            d.ellipse([x, y, x + 7, y + 7], fill=(120, 120, 120))
    d.text((400, 870), "BOOM!", font=_font(84, True), fill=(0, 0, 0), anchor="mm")
    page = tmp_path / "tone-boom.png"
    img.save(page)
    region = {
        "id": "r4", "original_text": "BOOM!", "translation": "DHAM!",
        "region_type": "dialogue", "bbox": [300, 745, 700, 845],
        "bubble_bbox": [280, 720, 720, 870], "bubble_shape": "rect",
        "preserve_original": False, "safe_clean": True, "line_height": 70,
    }
    out = image_cleaner.clean_image(page, tmp_path / "cleaned.png", [region])
    cleaned = cv2.imread(str(out))
    original = cv2.imread(str(page))
    # bubble seema ke bahar: ek pixel bhi nahi badla
    bx1, by1 = int(0.280 * W), int(0.720 * H)
    bx2, by2 = int(0.720 * W), int(0.870 * H)
    outside = np.ones(cleaned.shape[:2], dtype=bool)
    outside[by1:by2, bx1:bx2] = False
    assert np.array_equal(cleaned[outside], original[outside])
    # panel border salamat, aur mask ke andar laal aaya (model chala)
    assert (cleaned[640, 400] < 60).all()
    red = ((cleaned[:, :, 2] > 200) & (cleaned[:, :, 0] < 80)).sum()
    assert red > 500


def test_preserved_region_untouched(page, tmp_path):
    region = sfx_region()
    region["preserve_original"] = True
    region["safe_clean"] = False
    out = image_cleaner.clean_image(page, tmp_path / "cleaned.png", [region])
    assert np.array_equal(cv2.imread(str(out)), cv2.imread(str(page)))
