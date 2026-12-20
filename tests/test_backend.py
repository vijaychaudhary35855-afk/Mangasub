"""MangaSub backend tests. Run: .venv/bin/python -m pytest tests/ -q
(or plain: .venv/bin/python tests/test_backend.py)"""
import io
import os
import stat
import sys
import tempfile
import time
import zipfile
from pathlib import Path

# Isolated storage BEFORE importing the app
_TMP = tempfile.mkdtemp(prefix="mangasub-test-")
os.environ["MANGASUB_STORAGE"] = _TMP
os.environ["MANGASUB_RETRY_BASE"] = "0.01"
for _v in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "MANGASUB_ENCRYPTION_SECRET"):
    os.environ.pop(_v, None)

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

import fitz  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from main import app  # noqa: E402

client = TestClient(app)
STATE = {}
PAGE_W, PAGE_H = 600, 800


def make_pdf_bytes(pages=2):
    doc = fitz.open()
    texts = ["Hello, how are you today?", "I am fine, thank you very much!"]
    for i in range(pages):
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        # bubble-like ellipse
        page.draw_oval(fitz.Rect(100, 100, 500, 320), color=(0, 0, 0), width=2)
        page.insert_textbox(fitz.Rect(150, 170, 450, 260), texts[i % len(texts)],
                            fontsize=22, align=1)
        page.insert_text((80, 700), f"Page {i + 1} narration text here.", fontsize=14)
    buf = doc.tobytes()
    doc.close()
    return buf


def norm(x, y):
    return [x / PAGE_W * 1000, y / PAGE_H * 1000]


def bubble_region(translation="Namaste, tum kaise ho aaj?"):
    x1, y1 = norm(150, 170)
    x2, y2 = norm(450, 260)
    bx1, by1 = norm(110, 110)
    bx2, by2 = norm(490, 310)
    return {
        "id": "r1", "original_text": "Hello, how are you today?",
        "translation": translation, "region_type": "dialogue",
        "bbox": [x1, y1, x2, y2], "bubble_bbox": [bx1, by1, bx2, by2],
        "polygon": [[x1, y1], [x2, y1], [x2, y2], [x1, y2]],
        "reading_order": 1, "confidence": 0.95, "preserve_original": False,
        "needs_review": False, "font_size_pct": 100, "bold": False,
        "italic": False, "alignment": "center", "overflow": False,
    }


def wait_project(pid, statuses, timeout=15):
    deadline = time.time() + timeout
    project = None
    while time.time() < deadline:
        project = client.get(f"/api/projects/{pid}").json()
        if project["status"] in statuses:
            return project
        time.sleep(0.1)
    raise AssertionError(f"project status {project and project['status']} not in {statuses}")


def test_health_and_settings_roundtrip():
    assert client.get("/api/health").json() == {"ok": True, "storage": "local"}
    settings = client.get("/api/settings").json()
    for field in ("style", "font_family", "font_size_pct", "text_color", "alignment",
                  "dpi", "confidence_threshold", "preserve_sfx", "auto_translate",
                  "manual_review"):
        assert field in settings
    settings.update({"style": "Casual", "dpi": 200, "font_size_pct": 90,
                     "preserve_sfx": True})
    saved = client.put("/api/settings", json=settings).json()
    assert saved["style"] == "Casual" and saved["dpi"] == 200
    assert client.get("/api/settings").json()["font_size_pct"] == 90
    # restore defaults-ish for later tests
    settings.update({"style": "Natural", "font_size_pct": 100})
    client.put("/api/settings", json=settings)


def test_upload_and_render():
    resp = client.post(
        "/api/projects",
        files={"file": ("chapter1.pdf", make_pdf_bytes(2), "application/pdf")},
        data={"dpi": "200"})
    assert resp.status_code == 200, resp.text
    project = resp.json()
    STATE["pid"] = project["id"]
    assert project["status"] == "uploaded"
    assert project["page_count"] == 2
    assert len(project["pages"]) == 2
    for page in project["pages"]:
        assert page["status"] == "pending"
        assert page["regions"] == [] and page["error"] is None
        assert page["width"] > 1000 and page["height"] > 1000
    # rendered original image served, translated not yet -> clean 404
    img = client.get(f"/api/projects/{STATE['pid']}/pages/1/image/original")
    assert img.status_code == 200 and img.content[:8] == b"\x89PNG\r\n\x1a\n"
    missing = client.get(f"/api/projects/{STATE['pid']}/pages/1/image/translated")
    assert missing.status_code == 404
    # list + get
    assert any(p["id"] == STATE["pid"] for p in client.get("/api/projects").json())
    assert client.get(f"/api/projects/{STATE['pid']}").json()["id"] == STATE["pid"]
    assert client.get("/api/projects/nope").status_code == 404


def test_invalid_pdf_rejected():
    resp = client.post("/api/projects",
                       files={"file": ("fake.pdf", b"not a pdf at all", "application/pdf")})
    assert resp.status_code == 400


def test_process_without_key_fails_cleanly_no_fake_regions():
    pid = STATE["pid"]
    resp = client.post(f"/api/projects/{pid}/process", json={"pages": None})
    assert resp.status_code == 200
    project = wait_project(pid, {"paused", "failed", "cancelled", "completed"})
    assert project["status"] in ("paused", "failed")
    assert project["error"] and "API" in project["error"]
    page1 = project["pages"][0]
    assert page1["status"] in ("failed", "paused")
    assert page1["regions"] == []  # bilkul fake result nahi
    assert page1["error"]
    # cancel endpoint works too
    assert client.post(f"/api/projects/{pid}/cancel").status_code == 200


def test_keys_masked_never_leaked():
    fake = "AIzaSyFAKEKEYFORTEST1234wxyz"
    STATE["fake_key"] = fake
    resp = client.put("/api/keys/1", json={"api_key": fake})
    assert resp.status_code == 200
    assert fake not in resp.text
    data = client.get("/api/keys").json()
    assert fake not in str(data)
    assert len(data["slots"]) == 5
    slot1 = data["slots"][0]
    assert slot1["configured"] is True
    assert slot1["masked"] == "••••wxyz"
    assert slot1["active"] is True and data["active_slot"] == 1
    assert data["slots"][1]["configured"] is False
    assert data["slots"][1]["masked"] is None
    # model set + activate
    resp = client.put("/api/keys/1/model", json={"model": "models/gemini-test"})
    assert resp.json()["slots"][0]["model"] == "models/gemini-test"
    assert fake not in resp.text
    assert client.post("/api/keys/2/activate").status_code == 400  # khaali slot
    # keys.json permission 0600
    keys_file = Path(_TMP) / "keys.json"
    assert stat.S_IMODE(keys_file.stat().st_mode) == 0o600


def test_key_test_endpoint_bad_key_ok_false():
    resp = client.post("/api/keys/1/test")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert data["error"]
    assert STATE["fake_key"] not in resp.text
    # empty slot also ok:false
    assert client.post("/api/keys/3/test").json()["ok"] is False


def test_retranslate_without_model_clean_error():
    pid = STATE["pid"]
    # pehle ek region daalo taaki retranslate try ho sake
    page = client.put(f"/api/projects/{pid}/pages/1/regions",
                      json={"regions": [bubble_region()]}).json()
    assert page["status"] == "done"
    # slot 2 me key hai par model nahi -> active karke retranslate
    client.put("/api/keys/2", json={"api_key": "AIzaSyANOTHERFAKEKEY5678abcd"})
    client.post("/api/keys/2/activate")
    resp = client.post(f"/api/projects/{pid}/pages/1/regions/r1/retranslate")
    assert resp.status_code == 400
    assert "model" in resp.json()["detail"].lower()
    client.post("/api/keys/1/activate")  # wapas


def test_regions_put_retypesets():
    pid = STATE["pid"]
    page = client.put(f"/api/projects/{pid}/pages/1/regions",
                      json={"regions": [bubble_region("Namaste dost, kya haal hai?")]}).json()
    assert page["regions"][0]["translation"] == "Namaste dost, kya haal hai?"
    assert page["regions"][0]["overflow"] is False
    for kind in ("cleaned", "translated"):
        img = client.get(f"/api/projects/{pid}/pages/1/image/{kind}")
        assert img.status_code == 200 and img.content[:8] == b"\x89PNG\r\n\x1a\n"
    # page 2 bhi done karo taaki export poora ho
    client.put(f"/api/projects/{pid}/pages/2/regions",
               json={"regions": [bubble_region("Main theek hoon, shukriya!")]})
    project = client.get(f"/api/projects/{pid}").json()
    assert project["status"] == "completed"
    assert project["translated_pages"] == 2


def test_cleaner_and_typesetter_direct():
    from services import image_cleaner, typesetter

    work = Path(_TMP) / "direct"
    work.mkdir(exist_ok=True)
    img = Image.new("RGB", (800, 1000), "white")
    draw = ImageDraw.Draw(img)
    draw.ellipse([100, 100, 700, 400], outline="black", width=3)
    draw.text((250, 220), "HELLO THERE FRIEND", fill="black")
    src = work / "page.png"
    img.save(src)
    region = {
        "id": "r1", "original_text": "HELLO THERE FRIEND",
        "translation": "Namaste dost, kaise ho?",
        "region_type": "dialogue",
        "bbox": [300, 200, 700, 280], "bubble_bbox": [140, 120, 860, 380],
        "polygon": [], "reading_order": 1, "confidence": 0.9,
        "preserve_original": False, "needs_review": False,
        "font_size_pct": 100, "bold": True, "italic": False,
        "alignment": "center", "overflow": False,
    }
    tiny = dict(region)
    tiny.update({"id": "r2", "translation": "Ye bahut lambi line hai jo chhoti si jagah me bilkul fit nahi hogi chahe kuch bhi kar lo dost",
                 "bbox": [100, 600, 160, 640], "bubble_bbox": [100, 600, 165, 645]})
    cleaned = image_cleaner.clean_image(src, work / "cleaned.png", [region])
    # text area saaf hona chahiye (lagbhag safed)
    crop = Image.open(cleaned).convert("L").crop((260, 210, 540, 270))
    pixels = list(crop.getdata())
    assert sum(pixels) / len(pixels) > 240
    regions = typesetter.typeset_image(cleaned, work / "translated.png",
                                       [dict(region), tiny], {"font_family": "DejaVu Sans",
                                                              "text_color": "#111111",
                                                              "alignment": "center",
                                                              "font_size_pct": 100})
    assert (work / "translated.png").exists()
    assert regions[0]["overflow"] is False
    assert regions[1]["overflow"] is True


def test_exports():
    pid = STATE["pid"]
    resp = client.get(f"/api/projects/{pid}/export/pdf")
    assert resp.status_code == 200
    assert "chapter1_Hinglish.pdf" in resp.headers.get("content-disposition", "")
    doc = fitz.open(stream=resp.content, filetype="pdf")
    assert doc.page_count == 2
    rect = doc.load_page(0).rect
    assert abs(rect.width - PAGE_W) < 1 and abs(rect.height - PAGE_H) < 1
    doc.close()

    resp = client.get(f"/api/projects/{pid}/export/zip")
    assert resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        assert sorted(zf.namelist()) == ["page-001.png", "page-002.png"]

    resp = client.get(f"/api/projects/{pid}/export/png/1")
    assert resp.status_code == 200 and resp.content[:8] == b"\x89PNG\r\n\x1a\n"

    resp = client.get(f"/api/projects/{pid}/export/compare/1")
    assert resp.status_code == 200
    compare = Image.open(io.BytesIO(resp.content))
    original = Image.open(io.BytesIO(
        client.get(f"/api/projects/{pid}/pages/1/image/original").content))
    assert compare.width == original.width * 2
    assert compare.height == original.height


def test_stats_and_delete():
    stats = client.get("/api/stats").json()
    assert stats["total_projects"] >= 1
    assert stats["total_pages"] == 2
    assert stats["translated_pages"] == 2
    assert stats["completed_projects"] == 1
    # key delete
    data = client.delete("/api/keys/2").json()
    assert data["slots"][1]["configured"] is False
    # project delete
    pid = STATE["pid"]
    assert client.delete(f"/api/projects/{pid}").json() == {"ok": True}
    assert client.get(f"/api/projects/{pid}").status_code == 404
    assert not (Path(_TMP) / "projects" / pid).exists()


def test_model_badges_and_recommendation():
    from services.translator import annotate_model, recommended_model

    best = annotate_model("models/gemini-3.8-flash")
    assert best["badge"] == "Quality/mushkil page" and best["rank"] == 1
    lite = annotate_model("models/gemini-3.5-flash-lite")
    assert "Roz ka best" in lite["badge"] and lite["rank"] == 0
    hydro = annotate_model("models/gemini-4-hydrogen")
    assert "Tez dimaag" in hydro["badge"] and hydro["rank"] == 2
    for paid_name in ("models/gemini-3.8-carbon", "models/gemini-3.8-neon",
                      "models/gemini-2.5-pro", "models/gemini-2.5-flash-image"):
        m = annotate_model(paid_name)
        assert m["paid"] is True and m["badge"] == "Paid", paid_name
    assert recommended_model([lite, best]) == "models/gemini-3.5-flash-lite"
    assert recommended_model([annotate_model("models/gemini-2.5-pro"), lite]) \
        == "models/gemini-3.5-flash-lite"


def test_upload_fast_thumb_and_lazy_original():
    resp = client.post(
        "/api/projects",
        files={"file": ("speed.pdf", make_pdf_bytes(3), "application/pdf")})
    assert resp.status_code == 200, resp.text
    project = resp.json()
    assert project["dpi"] == 200  # default DPI ab 200 hai
    pid = project["id"]
    thumb = client.get(f"/api/projects/{pid}/pages/1/image/thumb")
    assert thumb.status_code == 200
    assert thumb.content[:2] == b"\xff\xd8"  # JPEG
    assert len(thumb.content) < 200_000  # halki thumbnail
    img = client.get(f"/api/projects/{pid}/pages/2/image/original")
    assert img.status_code == 200 and img.content[:8] == b"\x89PNG\r\n\x1a\n"
    STATE["speed_pid"] = pid


def test_parallel_processing_and_quota_pause(monkeypatch):
    from services import processing
    from services.translator import QuotaError

    resp = client.post(
        "/api/projects",
        files={"file": ("parallel.pdf", make_pdf_bytes(6), "application/pdf")})
    pid = resp.json()["id"]

    active = {"now": 0, "max": 0}
    import threading as _th
    lock = _th.Lock()

    def slow_ocr(project, pages, settings, pacer=None, use_cache=True):
        with lock:
            active["now"] += len(pages)
            active["max"] = max(active["max"], active["now"])
        time.sleep(0.3)
        with lock:
            active["now"] -= len(pages)
        return {"regions": {n: [bubble_region()] for n, _ in pages},
                "cached": {}, "errors": {}, "pause_error": None}

    monkeypatch.setattr(processing.manga_ocr, "batch_size", lambda settings: 2)
    monkeypatch.setattr(processing.manga_ocr, "ocr_pages_batch", slow_ocr)
    t0 = time.time()
    client.post(f"/api/projects/{pid}/process", json={"pages": None})
    project = wait_project(pid, {"completed", "failed", "paused"}, timeout=30)
    elapsed = time.time() - t0
    assert project["status"] == "completed", project["error"]
    assert active["max"] >= 2, f"parallel nahi hua: max {active['max']} page ek saath"
    assert elapsed < 3.5, f"bahut slow: {elapsed:.2f}s"

    # quota: job pause hona chahiye, key auto-shift bilkul nahi
    resp = client.post(
        "/api/projects",
        files={"file": ("quota.pdf", make_pdf_bytes(6), "application/pdf")})
    qpid = resp.json()["id"]

    def quota_ocr(project, pages, settings, pacer=None, use_cache=True):
        return {"regions": {}, "cached": {}, "errors": {},
                "pause_error": "API limit khatam ho gayi (429 quota)."}

    monkeypatch.setattr(processing.manga_ocr, "ocr_pages_batch", quota_ocr)
    client.post(f"/api/projects/{qpid}/process", json={"pages": None})
    project = wait_project(qpid, {"paused", "failed", "completed"}, timeout=30)
    assert project["status"] == "paused"
    assert "limit" in (project["error"] or "")
    statuses = [p["status"] for p in project["pages"]]
    assert "done" not in statuses
    assert "pending" in statuses  # bache page resume ke liye pending


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))


def test_supabase_storage_encrypts_key_and_survives_restart(monkeypatch):
    """Fake Supabase: key encrypted save ho, cache saaf (restart) ke baad bhi mile."""
    from services import storage as st
    db = {}
    def fake_call(method, path, body=None, raw=None, content_type=None, extra_headers=None):
        if path.startswith("/rest/v1/mangasub_kv"):
            if method == "POST":
                db[body["key"]] = body["value"]; return 201, {}
            if method == "DELETE":
                db.pop(path.split("key=eq.")[1], None); return 204, {}
            if "key=like." in path:
                return 200, [{"key": k} for k in db if k.startswith("project:")]
            key = path.split("key=eq.")[1].split("&")[0]
            return 200, ([{"value": db[key]}] if key in db else [])
        return 404, {}
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-key")
    monkeypatch.setenv("MANGASUB_ENCRYPTION_SECRET", "test-secret")
    monkeypatch.setattr(st, "_remote_call", fake_call)
    st._KV_CACHE.clear()
    try:
        st.set_key(2, "AIzaFAKEKEY1234567890abcd")
        st.set_model(2, "gemini-3.8-flash")
        saved = db["keys"]["slots"]["2"]
        assert "api_key" not in saved and "AIzaFAKE" not in str(db)
        assert saved["api_key_enc"]
        st.save_settings({**st.get_settings(), "dpi": 250})
        st.save_project({"id": "projtest1", "pages": []})
        st._KV_CACHE.clear()  # restart jaisa: memory saaf, data DB me
        pub = st.keys_public()
        slot2 = pub["slots"][1]
        assert slot2["configured"] and slot2["masked"].endswith("abcd")
        assert slot2["model"] == "gemini-3.8-flash" and pub["active_slot"] == 2
        assert st.get_key(2) == "AIzaFAKEKEY1234567890abcd"
        assert st.get_settings()["dpi"] == 250
        assert st.load_project("projtest1")["id"] == "projtest1"
        assert "projtest1" in st.list_project_ids()
        st.delete_key(2)
        st._KV_CACHE.clear()
        assert not st.keys_public()["slots"][1]["configured"]
    finally:
        st._KV_CACHE.clear()


def test_panel_safe_loose_gemini_box_does_not_ruin_panel():
    """Gemini ka bada bubble_box aaye to bhi panel/bubble border bache."""
    import numpy as np
    from PIL import ImageFont
    from models.schemas import normalize_region
    from services import image_cleaner, ocr_boxes, panel_safe, typesetter

    work = Path(_TMP) / "panel-safe"
    work.mkdir(exist_ok=True)
    img = Image.new("RGB", (1200, 1700), (245, 245, 245))
    d = ImageDraw.Draw(img)
    bold = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 44)
    d.rectangle([40, 40, 1160, 820], outline=(0, 0, 0), width=6)      # panel
    for y in range(70, 800, 26):                                        # screentone
        for x in range(70, 1140, 26):
            d.ellipse([x, y, x + 5, y + 5], fill=(190, 190, 190))
    d.ellipse([700, 300, 1000, 600], outline=(0, 0, 0), width=5, fill=(255, 255, 255))
    d.ellipse([780, 430, 810, 460], fill=(0, 0, 0))                    # aankh
    d.ellipse([90, 90, 620, 360], outline=(0, 0, 0), width=5, fill=(255, 255, 255))
    d.text((355, 165), "What are you", font=bold, fill=(0, 0, 0), anchor="mm")
    d.text((355, 225), "doing here?!", font=bold, fill=(0, 0, 0), anchor="mm")
    src = work / "page.png"
    img.save(src)
    settings = {"preserve_sfx": True, "translate_sfx": False, "ocr_refine": True}
    # Gemini jaise loose box: bubble poore panel jitna
    raw = {"id": "r1", "original_text": "What are you doing here?!",
           "translation": "Tum yahan kya kar rahe ho?!", "region_type": "dialogue",
           "bbox": [110, 70, 500, 160], "bubble_bbox": [60, 40, 560, 300],
           "reading_order": 1, "confidence": 0.95, "bold": True}
    region = normalize_region(raw, 0, settings)
    fake_lines = [
        {"text": "What are you", "score": 0.99, "bbox": [156, 83, 438, 114]},
        {"text": "doing here?!", "score": 1.0, "bbox": [163, 116, 430, 149]},
    ]
    regions = ocr_boxes.match_regions([region], fake_lines)
    assert regions[0]["bbox"][0] > 140  # box tight ho gaya
    assert regions[0]["line_height"] > 20
    regions = panel_safe.refine_regions(src, regions, settings)
    regions = [normalize_region(r, 0, settings) for r in regions]
    bubble = regions[0]["bubble_bbox"]
    assert bubble[2] < 540 and bubble[3] < 230  # asal oval, panel nahi
    assert regions[0]["bubble_shape"] == "ellipse"
    cleaned = image_cleaner.clean_image(src, work / "cleaned.png", regions)
    out = typesetter.typeset_image(cleaned, work / "translated.png", regions,
                                   {"font_family": "DejaVu Sans", "text_color": "#111111",
                                    "alignment": "center", "font_size_pct": 100})
    before = np.asarray(Image.open(src).convert("L"))
    after = np.asarray(Image.open(work / "translated.png").convert("L"))
    # panel border aur aankh bilkul waisi ki waisi
    assert (before[40:47, 40:1160] == after[40:47, 40:1160]).all()
    assert (before[430:461, 780:811] == after[430:461, 780:811]).all()
    # bubble border bacha (upar wala hissa kaala hi hai)
    assert after[90:96, 340:370].min() < 60
    # naya text bubble ke bahar nahi gaya (bubble ke neeche screentone waisa)
    assert (before[420:500, 150:550] == after[420:500, 150:550]).all()
    assert out[0]["overflow"] is False
    # prompt wala JSON format
    assert out[0]["translated_text"] and out[0]["type"] == "speech_bubble"
    assert out[0]["width"] > 0 and out[0]["height"] > 0


def test_sfx_translate_setting_and_schema_aliases():
    from models.schemas import normalize_region
    raw = {"id": 1, "original_text": "BOOM!", "translated_text": "DHADAM!",
           "x": 100, "y": 200, "width": 180, "height": 60,
           "type": "sfx", "reading_order": 1, "confidence": 0.96}
    kept = normalize_region(raw, 0, {"preserve_sfx": True, "translate_sfx": False})
    assert kept["preserve_original"] is True
    assert kept["bbox"] == [100, 200, 280, 260]
    assert kept["translation"] == "DHADAM!"
    changed = normalize_region(raw, 0, {"preserve_sfx": True, "translate_sfx": True})
    assert changed["preserve_original"] is False
