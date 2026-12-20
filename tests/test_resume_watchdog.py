"""Atka-job resume/watchdog/heartbeat + Render RAM guard tests.

Nakli jawab hi hai — asli Gemini key/quota kabhi nahi. Storage har
test ka alag folder, Supabase env hata kar.

Run: .venv/bin/python -m pytest tests/test_resume_watchdog.py -q
"""
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="mangasub-resume-test-")
os.environ.setdefault("MANGASUB_STORAGE", _TMP)
os.environ["MANGASUB_RETRY_BASE"] = "0.01"
for _v in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY",
           "MANGASUB_ENCRYPTION_SECRET", "RENDER"):
    os.environ.pop(_v, None)

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

import pytest  # noqa: E402
from PIL import Image  # noqa: E402

from services import (bubble_detector, inpaint_model, manga_ocr,  # noqa: E402
                      processing, storage, translator)


@pytest.fixture()
def isolated_storage(tmp_path, monkeypatch):
    monkeypatch.setenv("MANGASUB_STORAGE", str(tmp_path))
    for var in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "RENDER",
                "MANGASUB_INPAINT_MODEL", "MANGASUB_INPAINT_MIN_FREE_MB"):
        monkeypatch.delenv(var, raising=False)
    storage._KV_CACHE.clear()
    yield tmp_path
    storage._KV_CACHE.clear()


def _old_iso(minutes=10):
    return (datetime.now(timezone.utc)
            - timedelta(minutes=minutes)).isoformat()


def make_project(pid, status="processing", updated_at=None, pages=3,
                 done=0, auto_resume_count=0):
    project = {
        "id": pid, "status": status, "error": None,
        "auto_resume_count": auto_resume_count,
        "pages": [{"page": i, "status": "done" if i <= done else "pending",
                   "stage": None, "regions": [], "error": None}
                  for i in range(1, pages + 1)],
    }
    storage.save_project(project)
    if updated_at is not None:
        # save_project updated_at taaza kar deta hai; purana haal file me
        # seedha likho (restart ke baad atka job aisa hi dikhta hai)
        path = storage.project_dir(pid) / "state.json"
        data = json.loads(path.read_text())
        data["updated_at"] = updated_at
        path.write_text(json.dumps(data))
    return project


# ------------------------------------------------------------ resume
def test_stale_processing_resume(isolated_storage, monkeypatch):
    make_project("stale1", updated_at=_old_iso(10), done=1)
    make_project("paused1", status="paused", updated_at=_old_iso(10))
    make_project("done1", status="completed", updated_at=_old_iso(10))
    make_project("running1", updated_at=_old_iso(10))
    started = []
    monkeypatch.setattr(processing, "start_processing",
                        lambda pid: started.append(pid) or True)
    monkeypatch.setattr(processing, "is_running",
                        lambda pid: pid == "running1")
    resumed = processing.resume_stale_jobs()
    assert resumed == ["stale1"]
    assert started == ["stale1"]
    # auto-resume ginti badhi (cap ke liye)
    assert storage.load_project("stale1")["auto_resume_count"] == 1


def test_fresh_but_not_running_also_resumes(isolated_storage, monkeypatch):
    """Restart turant hua ho to updated_at taaza hota hai, par thread
    mar chuka hai — job phir bhi uthna chahiye (Kua wala case)."""
    make_project("fresh1", updated_at=storage.now_iso())
    monkeypatch.setattr(processing, "start_processing", lambda pid: True)
    monkeypatch.setattr(processing, "is_running", lambda pid: False)
    assert processing.resume_stale_jobs() == ["fresh1"]


def test_auto_resume_cap_pauses_with_clean_error(isolated_storage,
                                                 monkeypatch):
    make_project("loop1", updated_at=_old_iso(10),
                 auto_resume_count=processing.MAX_AUTO_RESUMES)
    monkeypatch.setattr(processing, "start_processing",
                        lambda pid: pytest.fail("cap ke baad resume nahi"))
    monkeypatch.setattr(processing, "is_running", lambda pid: False)
    assert processing.resume_stale_jobs() == []
    project = storage.load_project("loop1")
    assert project["status"] == "paused"
    assert "manual resume" in project["error"]


def test_resume_skips_done_pages_and_completes(isolated_storage,
                                               tmp_path, monkeypatch):
    """Asli _run thread: done page skip, baki page ho kar completed."""
    make_project("job1", updated_at=_old_iso(10), pages=3, done=1)
    img = tmp_path / "page.png"
    Image.new("RGB", (400, 560), (255, 255, 255)).save(img)
    ocr_calls = []

    def fake_ocr_batch(snapshot, rendered, settings, pacer=None,
                       use_cache=True):
        ocr_calls.append([n for n, _ in rendered])
        return {"regions": {n: [] for n, _ in rendered},
                "cached": {n: False for n, _ in rendered},
                "errors": {}, "pause_error": None}

    monkeypatch.setattr(processing.manga_ocr, "ocr_pages_batch",
                        fake_ocr_batch)
    monkeypatch.setattr(processing.manga_ocr, "batch_size",
                        lambda settings: 4)
    monkeypatch.setattr(processing.manga_ocr, "make_pacer",
                        lambda settings: None)
    monkeypatch.setattr(processing.pdf_processor, "ensure_page_rendered",
                        lambda *a, **k: img)
    monkeypatch.setattr(
        processing, "_finish_page",
        lambda snapshot, page_no, original, regions, settings,
        pacer=None, on_pause=None: regions)
    assert processing.resume_stale_jobs() == ["job1"]
    deadline = time.time() + 10
    project = None
    while time.time() < deadline:
        project = storage.load_project("job1")
        if project["status"] == "completed":
            break
        time.sleep(0.05)
    assert project["status"] == "completed"
    assert ocr_calls == [[2, 3]]  # page 1 done tha, skip hua
    assert all(p["status"] == "done" for p in project["pages"])
    assert project["auto_resume_count"] == 0  # safal hone par reset


# ------------------------------------------------------------ heartbeat
def test_heartbeat_touches_updated_at(isolated_storage):
    make_project("hb1", updated_at=_old_iso(10))
    processing._touch_heartbeat("hb1")
    age = processing._updated_age_s(storage.load_project("hb1"))
    assert age is not None and age < 60
    # processing na ho to heartbeat haath nahi lagata
    make_project("hb2", status="paused", updated_at=_old_iso(10))
    processing._touch_heartbeat("hb2")
    assert storage.load_project("hb2")["updated_at"] < _old_iso(9)


def test_save_fail_does_not_kill_job(isolated_storage, monkeypatch):
    make_project("save1")
    def boom(project):
        raise RuntimeError("Supabase save fail")
    monkeypatch.setattr(storage, "save_project", boom)
    got = processing._update("save1", lambda p: p.update(error="x"))
    assert got is not None and got["error"] == "x"  # exception nahi utha


# ------------------------------------------------------------ RAM guard
def test_render_serial_and_inpaint_off(isolated_storage, monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("MANGASUB_CONCURRENCY", "4")
    assert processing._concurrency() == 1
    assert manga_ocr._ocr_workers(4) == 1
    # MI-GAN Render par default band, setting ON ho tab bhi
    assert inpaint_model.enabled({"use_inpaint_model": True}) is False
    assert inpaint_model._min_free_mb() == 450.0
    # env se chalu ho sakta hai (RAM guard phir bhi sakht rahega)
    monkeypatch.setenv("MANGASUB_INPAINT_MODEL", "1")
    assert inpaint_model.enabled({"use_inpaint_model": True}) is True
    monkeypatch.delenv("RENDER")
    monkeypatch.delenv("MANGASUB_INPAINT_MODEL")
    assert manga_ocr._ocr_workers(4) == 3
    assert inpaint_model.enabled({"use_inpaint_model": True}) is True


def test_download_fail_once_per_process(tmp_path, monkeypatch):
    monkeypatch.setenv("MANGASUB_MODEL_DIR", str(tmp_path))
    calls = []

    def boom(*a, **k):
        calls.append(1)
        raise OSError("network band")

    monkeypatch.setattr(bubble_detector.urllib.request, "urlopen", boom)
    name = "fail-once-test.onnx"
    bubble_detector._download_failures.discard(name)
    try:
        assert bubble_detector.download_model(
            "https://example.invalid/m.onnx", name, 123, "0" * 64) is None
        assert bubble_detector.download_model(
            "https://example.invalid/m.onnx", name, 123, "0" * 64) is None
        assert len(calls) == 1  # dusri baar download try hi nahi hua
    finally:
        bubble_detector._download_failures.discard(name)


# ------------------------------------------------------------ timeout/batch
def test_gemini_timeout_90_default(monkeypatch):
    monkeypatch.delenv("MANGASUB_GEMINI_TIMEOUT_S", raising=False)
    assert translator._gemini_timeout_s() == 90.0
    monkeypatch.delenv("MANGASUB_GEMINI_DEADLINE_S", raising=False)
    assert translator._gemini_deadline_s() == 300.0


def test_batch_deadline_stops_single_retries(tmp_path, monkeypatch):
    img = tmp_path / "p.png"
    Image.new("RGB", (400, 560), (255, 255, 255)).save(img)
    entries = [{"key": i, "page_no": i, "label": f"PAGE {i}",
                "image": img, "previous_context": ""} for i in (1, 2)]
    calls = []

    def fake_post(api_key, model, payload, settings=None, pacer=None):
        calls.append(1)
        return {"candidates": [{"content": {"parts": [
            {"text": '{"pages": []}'}]}}]}

    monkeypatch.setattr(translator, "_post_generate", fake_post)
    monkeypatch.setattr(translator, "_gemini_deadline_s", lambda: 0.0)
    results, errors = translator.ocr_translate_pages(
        entries, "nakli-key", "gemini-3.5-flash-lite",
        {"rate_pacing": False})
    assert results == {}
    assert set(errors) == {1, 2}
    assert "5 minute" in str(errors[1])
    assert len(calls) == 1  # single retry deadline par ruk gaye


def test_first_batch_small():
    assert processing._batch_chunks(list(range(1, 11)), 4) == [
        [1, 2], [3], [4, 5, 6, 7], [8, 9, 10]]
    # size 2 par purana order waisa hi (pehle 3 priority)
    chunks = processing._batch_chunks(list(range(1, 11)), 2)
    assert chunks[:2] == [[1, 2], [3]]
    assert [n for c in chunks for n in c] == list(range(1, 11))
