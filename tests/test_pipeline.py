"""MangaSub pipeline tests — nakli Gemini jawab, asli key/quota kabhi nahi.

Run: .venv/bin/python -m pytest tests/test_pipeline.py -q
Storage hamesha alag test folder me (fixture), Supabase env hata kar.
"""
import base64
import io
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="mangasub-pipeline-test-")
os.environ.setdefault("MANGASUB_STORAGE", _TMP)
os.environ["MANGASUB_RETRY_BASE"] = "0.01"
for _v in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY",
           "MANGASUB_ENCRYPTION_SECRET"):
    os.environ.pop(_v, None)

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

import pytest  # noqa: E402
from PIL import Image  # noqa: E402

from services import manga_ocr, pdf_processor, processing, storage, translator  # noqa: E402
from services.translator import QuotaError  # noqa: E402

SETTINGS = {"style": "Natural", "preserve_sfx": True, "translate_sfx": False,
            "ocr_refine": False, "rate_pacing": False, "pages_per_call": 0,
            "gemini_image_px": 1280, "jpeg_quality": 80,
            "confidence_threshold": 0.7, "font_size_pct": 100,
            "alignment": "center"}


@pytest.fixture()
def isolated_storage(tmp_path, monkeypatch):
    """Har test ka apna storage — asli key/setting/project kabhi nahi."""
    monkeypatch.setenv("MANGASUB_STORAGE", str(tmp_path))
    for var in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY"):
        monkeypatch.delenv(var, raising=False)
    storage._KV_CACHE.clear()
    translator.reset_pacing()
    yield tmp_path
    storage._KV_CACHE.clear()
    translator.reset_pacing()


def make_page(tmp_path, name="page.png", size=(800, 1100), color=(255, 255, 255)):
    path = tmp_path / name
    Image.new("RGB", size, color).save(path)
    return path


def region(text="Hello Yamada", translation="Namaste Yamada", bbox=None,
           order=1, confidence=0.95):
    bbox = bbox or [100, 100, 500, 200]
    return {"original_text": text, "translation": translation,
            "region_type": "dialogue", "bbox": bbox, "bubble_bbox": bbox,
            "reading_order": order, "confidence": confidence,
            "preserve_original": False, "bold": False, "italic": False}


def gemini_reply(payload_obj):
    text = payload_obj if isinstance(payload_obj, str) else json.dumps(payload_obj)
    return {"candidates": [{"content": {"parts": [{"text": text}]}}]}


def payload_images(payload):
    parts = payload["contents"][0]["parts"]
    return [p for p in parts if "inline_data" in p]


def payload_text(payload):
    parts = payload["contents"][0]["parts"]
    return "\n".join(p.get("text", "") for p in parts)


# ---------------------------------------------------------- model badge
def test_model_badges_and_lite_default():
    lite = translator.annotate_model("models/gemini-3.5-flash-lite")
    assert lite["badge"] == "Roz ka best (fast, zyada page)"
    assert lite["rank"] == 0 and lite["recommended"] and not lite["paid"]
    flash = translator.annotate_model("models/gemini-3.8-flash")
    assert flash["badge"] == "Quality/mushkil page" and flash["rank"] == 1
    hydro = translator.annotate_model("models/gemini-4-hydrogen")
    assert "Tez dimaag" in hydro["badge"] and "slow" in hydro["badge"]
    assert hydro["rank"] == 2
    for paid_name in ("models/gemini-3.8-carbon", "models/gemini-2.5-pro",
                      "models/gemini-2.5-flash-image"):
        paid = translator.annotate_model(paid_name)
        assert paid["paid"] is True and paid["rank"] == 9  # sabse neeche
    # Naya default Lite hai; Lite na ho to Flash
    assert translator.recommended_model([flash, lite]) == lite["name"]
    assert translator.recommended_model([flash, hydro]) == flash["name"]
    ordered = sorted([hydro, flash, lite], key=lambda m: m["rank"])
    assert [m["rank"] for m in ordered] == [0, 1, 2]


def test_pages_per_call_auto_and_setting():
    assert translator.pages_per_call_for_model("gemini-3.5-flash-lite", {}) == 2
    assert translator.pages_per_call_for_model("gemini-3.8-flash", {}) == 4
    assert translator.pages_per_call_for_model("gemini-4-hydrogen", {}) == 4
    assert translator.pages_per_call_for_model(
        "gemini-3.8-flash", {"pages_per_call": 3}) == 3
    assert translator.pages_per_call_for_model(
        "gemini-3.8-flash", {"pages_per_call": 99}) == 6
    assert translator.pages_per_call_for_model(
        "gemini-3.5-flash-lite", {"pages_per_call": 0}) == 2


def test_settings_best_defaults_and_clamps(isolated_storage):
    settings = storage.get_settings()
    assert settings["pages_per_call"] == 0          # auto
    assert settings["rate_pacing"] is True          # pacing on
    assert settings["gemini_image_px"] == 1280
    assert settings["jpeg_quality"] == 80
    assert settings["ocr_refine"] is True
    saved = storage.save_settings({**settings, "gemini_image_px": 768,
                                   "pages_per_call": 99, "jpeg_quality": 10})
    assert saved["gemini_image_px"] == 1024  # 1024 se neeche clamp
    assert saved["pages_per_call"] == 6
    assert saved["jpeg_quality"] == 50
    assert translator.image_params({"gemini_image_px": 768})[0] == 1024
    assert translator.image_params({}) == (1280, 80)


def test_gemini_image_default_1280_jpeg80(tmp_path):
    path = make_page(tmp_path, size=(2000, 2600))
    b64 = translator._gemini_image_b64(path)
    img = Image.open(io.BytesIO(base64.b64decode(b64)))
    assert img.format == "JPEG"
    assert max(img.size) == 1280


# ---------------------------------------------------------- pacing
def test_rate_pacing_gap_logic():
    assert translator.pacing_gap_seconds("gemini-3.5-flash-lite", {}) == 4.5
    assert translator.pacing_gap_seconds("gemini-3.8-flash", {}) == 12.0
    assert translator.pacing_gap_seconds("gemini-4-hydrogen", {}) == 12.0
    assert translator.pacing_gap_seconds(
        "gemini-3.8-flash", {"rate_pacing": False}) == 0.0

    clock = {"now": 100.0}
    sleeps = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        clock["now"] += seconds

    pacer = translator.RatePacer("gemini-3.5-flash-lite", {},
                                 clock=lambda: clock["now"], sleep=fake_sleep)
    assert pacer.wait() == 0.0          # pehli call turant
    clock["now"] += 1.0                 # call 1 second chali
    assert pacer.wait() == pytest.approx(3.5)   # kul gap 4.5
    clock["now"] += 10.0                # lambi call ke baad extra wait nahi
    assert pacer.wait() == 0.0
    assert sleeps == [pytest.approx(3.5)]


# ---------------------------------------------------------- multi-page
def test_multi_page_parse_one_call(tmp_path, monkeypatch):
    pages = [make_page(tmp_path, f"p{i}.png", color=(250 - i, 250, 250))
             for i in range(1, 5)]
    calls = []

    def fake_post(api_key, model, payload, settings=None, pacer=None):
        calls.append(payload)
        return gemini_reply({"pages": [
            {"page": i, "regions": [region(f"Page {i} hello",
                                           f"Page {i} namaste")]}
            for i in range(1, 5)]})

    monkeypatch.setattr(translator, "_post_generate", fake_post)
    entries = [{"key": i, "page_no": i, "label": f"PAGE {i}",
                "image": pages[i - 1], "previous_context": "",
                "glossary": "Yamada = Yamada"} for i in range(1, 5)]
    results, errors = translator.ocr_translate_pages(
        entries, "nakli-key", "gemini-3.8-flash", SETTINGS)
    assert errors == {}
    assert len(calls) == 1                       # 4 page, 1 call
    assert len(payload_images(calls[0])) == 4
    text = payload_text(calls[0])
    for i in range(1, 5):
        assert f"PAGE {i}" in text
        assert results[i][0]["translation"] == f"Page {i} namaste"
    assert "Yamada = Yamada" in text             # glossary prompt me gaya


def test_missing_page_single_retry_only(tmp_path, monkeypatch):
    pages = [make_page(tmp_path, f"p{i}.png") for i in range(1, 4)]
    calls = []

    def fake_post(api_key, model, payload, settings=None, pacer=None):
        calls.append(payload)
        if len(payload_images(payload)) > 1:
            # Multi jawab me page 3 gayab
            return gemini_reply({"pages": [
                {"page": 1, "regions": [region("One", "Ek")]},
                {"page": 2, "regions": [region("Two", "Do")]}]})
        return gemini_reply({"regions": [region("Three", "Teen")]})

    monkeypatch.setattr(translator, "_post_generate", fake_post)
    entries = [{"key": i, "page_no": i, "label": f"PAGE {i}",
                "image": pages[i - 1]} for i in range(1, 4)]
    results, errors = translator.ocr_translate_pages(
        entries, "nakli-key", "gemini-3.8-flash", SETTINGS)
    assert errors == {}
    assert len(calls) == 2                       # 1 multi + sirf page 3 single
    assert len(payload_images(calls[1])) == 1
    assert results[3][0]["translation"] == "Teen"


def test_broken_json_single_retry_all(tmp_path, monkeypatch):
    pages = [make_page(tmp_path, f"p{i}.png") for i in range(1, 3)]
    calls = []

    def fake_post(api_key, model, payload, settings=None, pacer=None):
        calls.append(payload)
        if len(payload_images(payload)) > 1:
            return gemini_reply("ye JSON nahi hai {{{")
        return gemini_reply({"regions": [region()]})

    monkeypatch.setattr(translator, "_post_generate", fake_post)
    entries = [{"key": i, "page_no": i, "label": f"PAGE {i}",
                "image": pages[i - 1]} for i in range(1, 3)]
    results, errors = translator.ocr_translate_pages(
        entries, "nakli-key", "gemini-3.5-flash-lite", SETTINGS)
    assert errors == {} and set(results) == {1, 2}
    assert len(calls) == 3                       # 1 multi + 2 single


def test_quota_pauses_no_retry_no_key_shift(tmp_path, monkeypatch):
    pages = [make_page(tmp_path, f"p{i}.png") for i in range(1, 3)]
    calls = []

    def fake_post(api_key, model, payload, settings=None, pacer=None):
        calls.append(api_key)
        raise QuotaError()

    monkeypatch.setattr(translator, "_post_generate", fake_post)
    entries = [{"key": i, "page_no": i, "label": f"PAGE {i}",
                "image": pages[i - 1]} for i in range(1, 3)]
    with pytest.raises(QuotaError):
        translator.ocr_translate_pages(
            entries, "nakli-key", "gemini-3.5-flash-lite", SETTINGS)
    assert calls == ["nakli-key"]  # ek hi call, dusri key par shift nahi


# ---------------------------------------------------------- cache
def test_cache_hit_no_gemini_call(isolated_storage, tmp_path, monkeypatch):
    storage.set_key(1, "nakli-test-key")
    storage.set_model(1, "gemini-3.5-flash-lite")
    page = make_page(tmp_path)
    calls = []

    def fake_post(api_key, model, payload, settings=None, pacer=None):
        calls.append(payload)
        return gemini_reply({"regions": [region()]})

    monkeypatch.setattr(translator, "_post_generate", fake_post)
    project = {"id": "cachetest", "pages": [{"page": 1, "regions": []}]}
    first = manga_ocr.ocr_page(project, 1, page, SETTINGS)
    assert len(calls) == 1
    second = manga_ocr.ocr_page(project, 1, page, SETTINGS)
    assert len(calls) == 1                       # cache hit, call nahi hui
    assert second[0]["translation"] == first[0]["translation"]
    # Cache saaf karne ke baad fir call hogi
    assert storage.clear_page_cache() == 1
    manga_ocr.ocr_page(project, 1, page, SETTINGS)
    assert len(calls) == 2
    # Force (use_cache=False) par bhi nayi call
    manga_ocr.ocr_page(project, 1, page, SETTINGS, use_cache=False)
    assert len(calls) == 3


def test_cache_clear_api(isolated_storage):
    from fastapi.testclient import TestClient
    from main import app
    client = TestClient(app)
    storage.set_page_cache("abc123", [region()], model="m", style="Natural")
    resp = client.post("/api/cache/clear")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True and data["cleared"] == 1
    assert storage.get_page_cache("abc123") is None


# ---------------------------------------------------------- glossary
def test_glossary_storage_filter_and_prompt(isolated_storage, tmp_path,
                                            monkeypatch):
    entries = storage.save_glossary(
        "proj1", "Yamada = Yamada\nKaido = Kaido\nSensei = Sensei ji")
    assert [e["source"] for e in entries] == ["Yamada", "Kaido", "Sensei"]
    # Sirf page text me aayi entry prompt ke liye chuni jaye
    kept = manga_ocr.filter_glossary_entries(entries, "Hello Yamada, Sensei!")
    assert [e["source"] for e in kept] == ["Yamada", "Sensei"]
    # Page text pata na ho to saari entry
    assert len(manga_ocr.filter_glossary_entries(entries, "")) == 3

    project = {"id": "proj1", "pages": [{"page": 1, "regions": []}]}
    text = manga_ocr.glossary(project, 1, "Yamada aaya")
    assert "Yamada = Yamada" in text and "Kaido" not in text
    prompt = translator.build_page_prompt(SETTINGS, glossary=text)
    assert "Yamada = Yamada" in prompt

    # Region edit se naam badle to glossary update
    manga_ocr.learn_glossary_from_edit(
        "proj1",
        [{"id": "r1", "original_text": "Kaido", "translation": "Kaido"}],
        [{"id": "r1", "original_text": "Kaido", "translation": "Kaido bhai"}])
    saved = {e["source"]: e["target"] for e in storage.get_glossary("proj1")}
    assert saved["Kaido"] == "Kaido bhai"


def test_glossary_api(isolated_storage):
    from fastapi.testclient import TestClient
    from main import app
    client = TestClient(app)
    storage.save_project({"id": "glossproj", "name": "x", "status": "uploaded",
                          "pages": [], "created_at": storage.now_iso()})
    resp = client.put("/api/projects/glossproj/glossary",
                      json={"glossary": "Yamada = Yamada\nKaido = Kaido"})
    assert resp.status_code == 200, resp.text
    assert "Yamada = Yamada" in resp.json()["glossary"]
    got = client.get("/api/projects/glossproj/glossary").json()
    assert [e["source"] for e in got["entries"]] == ["Yamada", "Kaido"]
    assert client.get("/api/projects/nahi-hai/glossary").status_code == 404


def test_auto_glossary_extraction(isolated_storage):
    regions = [region("Yamada", "Yamada"),
               region("What are you doing here today?", "Tum yahan kya kar rahe ho?"),
               region("Kaido Shun", "Kaido Shun")]
    candidates = manga_ocr.extract_glossary_candidates(regions)
    assert [c["source"] for c in candidates] == ["Yamada", "Kaido Shun"]
    manga_ocr.learn_glossary("proj2", regions)
    assert [e["source"] for e in storage.get_glossary("proj2")] == [
        "Yamada", "Kaido Shun"]
    # User ki entry auto extraction se overwrite nahi hoti
    storage.update_glossary_entry("proj2", "Yamada", "Yamada ji")
    manga_ocr.learn_glossary("proj2", [region("Yamada", "Yamada")])
    saved = {e["source"]: e["target"] for e in storage.get_glossary("proj2")}
    assert saved["Yamada"] == "Yamada ji"


def test_context_history_summary_budget_and_reading_order():
    def done_page(no, texts):
        return {"page": no, "status": "done", "regions": [
            {"original_text": t, "translation": t + " hinglish",
             "reading_order": i + 1, "bbox": [0, i * 100, 100, i * 100 + 50],
             "preserve_original": False}
            for i, t in enumerate(texts)]}

    project = {"id": "ctx", "pages": [
        done_page(1, ["Purani baat " * 30]),
        done_page(2, ["Beech wali baat"]),
        done_page(3, ["Pehla dialogue", "Dusra dialogue"]),
        {"page": 4, "regions": []}]}
    context = manga_ocr.previous_context(project, 4, budget_chars=1600)
    assert len(context) <= 1600
    assert "Page 3 dialogue" in context
    assert context.index("Pehla dialogue") < context.index("Dusra dialogue")
    assert "summary" in context  # purane page summary roop me


# ---------------------------------------------------------- manhwa
def test_manhwa_tile_ranges_and_dedupe():
    assert pdf_processor.is_long_strip(800, 6000)
    assert not pdf_processor.is_long_strip(1200, 1700)
    ranges = pdf_processor.tile_ranges(6000)
    assert ranges[0][0] == 0 and ranges[-1][1] == 6000
    for y0, y1 in ranges:
        assert 1500 <= y1 - y0 <= 2000
    for (_, prev_end), (next_start, _) in zip(ranges, ranges[1:]):
        assert 300 <= prev_end - next_start <= 400  # overlap

    # Overlap hisse ka wahi bubble do tile se aaye to ek hi bache
    height = 6000
    # Dono tile me ek hi jagah (absolute y=3000) ka bubble
    tile_a = manga_ocr.map_tile_region(
        region("Hello", "Namaste", bbox=[100, 914, 500, 944]), 1400, 1750, height)
    tile_b = manga_ocr.map_tile_region(
        region("Hello", "Namaste", bbox=[100, 114, 500, 144]), 2800, 1750, height)
    other = manga_ocr.map_tile_region(
        region("Bye", "Alvida", bbox=[100, 100, 500, 160]), 0, 1750, height)
    deduped = manga_ocr.dedupe_regions([tile_a, tile_b, other])
    assert len(deduped) == 2
    assert {r["original_text"] for r in deduped} == {"Hello", "Bye"}


def test_manhwa_batch_tiles_map_and_dedupe(isolated_storage, tmp_path,
                                           monkeypatch):
    storage.set_key(1, "nakli-test-key")
    storage.set_model(1, "gemini-3.8-flash")
    height = 6000
    strip = make_page(tmp_path, "strip.png", size=(500, height))
    ranges = pdf_processor.tile_ranges(height)
    target_y = 3000  # overlap hisse me padta hai (tile 2 aur 3 dono me)

    def fake_post(api_key, model, payload, settings=None, pacer=None):
        # Label se tile pehchano; jo tile target_y ko dhake, wahi bubble do
        pages_out = []
        labels = [p["text"] for p in payload["contents"][0]["parts"]
                  if p.get("text", "").endswith("ki image:")]
        for label in labels:
            part_no = int(label.split("PART ")[1].split("/")[0])
            idx = part_no
            y0, y1 = ranges[part_no - 1]
            regions = []
            if y0 <= target_y < y1:
                y_norm = (target_y - y0) / (y1 - y0) * 1000
                regions = [region("Hello strip", "Namaste strip",
                                  bbox=[100, y_norm, 600, y_norm + 30])]
            pages_out.append({"page": idx, "regions": regions})
        return gemini_reply({"pages": pages_out})

    monkeypatch.setattr(translator, "_post_generate", fake_post)
    project = {"id": "manhwa1", "pages": [{"page": 1, "regions": []}]}
    result = manga_ocr.ocr_pages_batch(project, [(1, strip)], SETTINGS)
    assert result["pause_error"] is None and result["errors"] == {}
    regions = result["regions"][1]
    assert len(regions) == 1  # duplicate tile wala hata
    assert regions[0]["original_text"] == "Hello strip"
    assert regions[0]["bbox"][1] == pytest.approx(target_y / height * 1000,
                                                  abs=1)


# ---------------------------------------------------------- priority/overlap
def test_first_three_pages_priority_chunks():
    chunks = processing._batch_chunks(list(range(1, 11)), 2)
    flat = [n for chunk in chunks for n in chunk]
    assert flat[:3] == [1, 2, 3]
    assert flat == list(range(1, 11))
    # Pehle 3 page ke batch poore pehle: page 4 teesre batch se pehle nahi
    assert chunks[:2] == [[1, 2], [3]]
    assert processing.priority_order([5, 1, 9, 2, 3]) == [1, 2, 3, 5, 9]


def test_rapidocr_overlaps_gemini_wait(isolated_storage, tmp_path, monkeypatch):
    storage.set_key(1, "nakli-test-key")
    storage.set_model(1, "gemini-3.5-flash-lite")
    pages = [(i, make_page(tmp_path, f"p{i}.png")) for i in (1, 2)]
    ocr_started = threading.Event()

    def fake_detect_lines(image_path, settings):
        ocr_started.set()
        return [{"text": "Hello Yamada", "score": 0.9,
                 "bbox": [100, 100, 500, 200]}]

    seen_during_gemini = {}

    def fake_post(api_key, model, payload, settings=None, pacer=None):
        seen_during_gemini["ocr_running"] = ocr_started.wait(timeout=2)
        return gemini_reply({"pages": [
            {"page": i, "regions": [region()]} for i in (1, 2)]})

    monkeypatch.setattr(manga_ocr.ocr_boxes, "detect_lines", fake_detect_lines)
    monkeypatch.setattr(translator, "_post_generate", fake_post)
    settings = {**SETTINGS, "ocr_refine": True}
    project = {"id": "overlap1",
               "pages": [{"page": i, "regions": []} for i in (1, 2)]}
    result = manga_ocr.ocr_pages_batch(project, pages, settings)
    assert result["errors"] == {} and set(result["regions"]) == {1, 2}
    assert seen_during_gemini["ocr_running"] is True
