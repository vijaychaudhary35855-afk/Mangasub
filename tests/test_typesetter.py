"""Typesetter tests: Comic Neue font, diamond fit, cap, overflow.

Run: .venv/bin/python -m pytest tests/test_typesetter.py -q
"""
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

from PIL import Image, ImageDraw  # noqa: E402

from services import typesetter as ts  # noqa: E402

LONG = ("Nahi nahi nahi, ye bilkul nahi ho sakta, main ye kabhi "
        "nahi maan sakta chahe kuch bhi ho jaye!")


def _draw():
    return ImageDraw.Draw(Image.new("RGB", (10, 10)))


def test_comic_neue_font_and_license_bundled():
    fonts = BACKEND / "assets" / "fonts"
    assert (fonts / "ComicNeue-Bold.ttf").exists()
    license_text = (fonts / "OFL.txt").read_text(encoding="utf-8")
    assert "SIL Open Font License" in license_text
    assert "Comic Neue" in license_text
    # default + purani default setting dono Comic Neue Bold dein
    for family in ("Comic Neue", "DejaVu Sans", "", "koi-ajnabee-font"):
        font = ts.load_font(family, 40)
        assert font.getname()[0] == "Comic Neue", family
        assert "Bold" in font.getname()[1], family


def test_best_defaults_kua_ko_kuch_set_na_karna_pade():
    assert ts.BEST_DEFAULTS == {"font_family": "Comic Neue",
                                "font_size_pct": 100,
                                "alignment": "center",
                                "text_color": "#111111",
                                "text_stroke": True,
                                "stroke_color": "auto"}


def test_diamond_factors_beech_me_sabse_zyada():
    for n in (3, 4, 5, 6, 7):
        factors = ts.diamond_factors(n)
        assert max(factors) == factors[n // 2] or max(factors) == factors[(n - 1) // 2]
        assert factors[0] < max(factors)
        assert factors[-1] < max(factors)


def test_diamond_fit_beech_wali_line_sabse_lambi():
    result = ts.fit_text(_draw(), LONG, bubble_w=500, bubble_h=260,
                         oval=True, cap_px=36)
    assert result["overflow"] is False
    widths = result["line_widths"]
    assert len(widths) >= 3
    middle = max(widths[len(widths) // 2 - 1:len(widths) // 2 + 1]) \
        if len(widths) % 2 == 0 else widths[len(widths) // 2]
    assert middle == max(widths)
    assert widths[0] < middle
    assert widths[-1] < middle
    # text bubble ka 65-75% hissa: chaudai/unchai seema ke andar
    assert max(widths) <= 0.75 * 500
    assert result["line_h"] * len(widths) <= 0.75 * 260 + 1


def test_font_cap_asal_akshar_se_bada_nahi():
    # pct 110 par bhi cap nahi tootega
    result = ts.fit_text(_draw(), "Tum yahan kya kar rahe ho?!",
                         bubble_w=800, bubble_h=500, oval=True,
                         pct=110, cap_px=30)
    assert result["size"] <= 30


def test_overflow_par_font_ghate_fir_warning_flag(tmp_path):
    # pehle font ghat kar fit: cap se chhota size, overflow nahi
    shrunk = ts.fit_text(_draw(), LONG, bubble_w=500, bubble_h=260,
                         oval=True, cap_px=36)
    assert shrunk["size"] < 36 and shrunk["overflow"] is False

    # bilkul chhoti jagah: sabse chhote font par bhi fit nahi -> flag
    result = ts.fit_text(_draw(), LONG + " " + LONG, bubble_w=90,
                         bubble_h=60, oval=True, cap_px=30)
    assert result["overflow"] is True
    assert result["size"] <= 8

    img = Image.new("RGB", (400, 400), "white")
    src = tmp_path / "page.png"
    img.save(src)
    region = {"id": "r1", "region_type": "dialogue",
              "bubble_shape": "ellipse", "translation": LONG + " " + LONG,
              "bbox": [400, 400, 600, 600],
              "bubble_bbox": [400, 400, 600, 600],
              "line_height": 75, "font_size_pct": 100}
    out = ts.typeset_image(src, tmp_path / "out.png", [region], {})
    assert out[0]["overflow"] is True
    assert out[0]["needs_review"] is True
    assert "overflow" in out[0]["typeset_warning"]
    # text bubble se bahar nahi gaya (bahar ka hissa safed hi hai)
    done = Image.open(tmp_path / "out.png").convert("L")
    outside = [done.crop((0, 0, 400, 155)), done.crop((0, 245, 400, 400)),
               done.crop((0, 155, 155, 245)), done.crop((245, 155, 400, 245))]
    for strip in outside:
        assert min(strip.getdata()) > 200


def test_narration_chaukor_aur_oval_diamond_pehchan():
    assert ts.is_oval_region({"region_type": "dialogue",
                              "bubble_shape": "ellipse"}) is True
    assert ts.is_oval_region({"region_type": "narration",
                              "bubble_shape": "ellipse"}) is False
    assert ts.is_oval_region({"region_type": "narration",
                              "bubble_shape": "rect"}) is False
    assert ts.is_oval_region({"region_type": "dialogue",
                              "bubble_shape": "rect"}) is False
    # shape na mile to dialogue ke liye surakshit diamond, narration rect
    assert ts.is_oval_region({"region_type": "dialogue"}) is True
    assert ts.is_oval_region({"region_type": "narration"}) is False

    # chaukor fit diamond se zyada chaudai le sakta hai (normal fit)
    text = "Us din ke baad sab kuch badal gaya tha aur kisi ko pata nahi tha"
    rect = ts.fit_text(_draw(), text, bubble_w=600, bubble_h=220,
                       oval=False, cap_px=36)
    assert rect["overflow"] is False
    assert max(rect["line_widths"]) > 0.72 * 600


def test_sample_text_color_original_rang():
    img = Image.new("RGB", (300, 120), "white")
    ImageDraw.Draw(img).text((20, 40), "HELLO DOST", fill=(200, 30, 30),
                             font=ts.load_font("Comic Neue", 40))
    sampled = ts.sample_text_color(img, [0, 0, 300, 120])
    r, g, b = ts._parse_color(sampled)
    assert r > 150 and g < 90 and b < 90  # laal ke paas

    dark = Image.new("RGB", (300, 120), (20, 20, 20))
    ImageDraw.Draw(dark).text((20, 40), "HELLO DOST", fill=(250, 250, 250),
                              font=ts.load_font("Comic Neue", 40))
    r, g, b = ts._parse_color(ts.sample_text_color(dark, [0, 0, 300, 120]))
    assert r > 220 and g > 220 and b > 220  # safed ke paas

    # khaali jagah par pakka sample nahi -> None
    assert ts.sample_text_color(Image.new("RGB", (100, 100), "white"),
                                [0, 0, 100, 100]) is None


def test_original_rang_aur_stroke_typeset_me(tmp_path):
    # gray (drawing jaisi) satah par kaala text + safed outline
    img = Image.new("RGB", (600, 400), (150, 150, 150))
    src = tmp_path / "gray.png"
    img.save(src)
    region = {"id": "r1", "region_type": "dialogue",
              "bubble_shape": "ellipse",
              "translation": "Arre dost, ye to kamaal ho gaya!",
              "bbox": [200, 300, 800, 700],
              "bubble_bbox": [100, 200, 900, 800],
              "line_height": 100, "font_size_pct": 100}
    out = ts.typeset_image(src, tmp_path / "out.png", [dict(region)], {})
    assert out[0]["typeset_stroke_width"] >= 1
    pixels = list(Image.open(tmp_path / "out.png").convert("RGB").getdata())
    assert any(r > 240 and g > 240 and b > 240 for r, g, b in pixels)  # safed outline
    assert any(r < 60 and g < 60 and b < 60 for r, g, b in pixels)     # kaala text

    # stroke band karne ka option
    off = dict(region, text_stroke=False)
    out = ts.typeset_image(src, tmp_path / "off.png", [off], {})
    assert out[0]["typeset_stroke_width"] == 0
    pixels = list(Image.open(tmp_path / "off.png").convert("RGB").getdata())
    assert not any(r > 240 and g > 240 and b > 240 for r, g, b in pixels)

    # original sampled rang default kaale se upar, chuna rang sabse upar
    red = dict(region, original_text_color="#c81e1e")
    out = ts.typeset_image(src, tmp_path / "red.png", [red],
                           {"text_color": "#111111"})
    assert out[0]["typeset_text_color"] == "#c81e1e"
    pixels = list(Image.open(tmp_path / "red.png").convert("RGB").getdata())
    assert any(r > 150 and g < 80 and b < 80 for r, g, b in pixels)
    out = ts.typeset_image(src, tmp_path / "blue.png", [dict(red)],
                           {"text_color": "#0033cc"})
    assert out[0]["typeset_text_color"] == "#0033cc"
