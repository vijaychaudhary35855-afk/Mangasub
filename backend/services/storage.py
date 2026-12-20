"""Storage: settings, API keys, project state, project files.

Do tareeke:
- SUPABASE_URL + SUPABASE_SERVICE_ROLE_KEY env ho to sab kuch Supabase me
  save hota hai (mangasub_kv table + private 'mangasub-files' bucket),
  taaki Render restart/deploy ke baad bhi key/model/setting/project bachein.
  Gemini key database me Fernet-encrypted rehti hai, saade text me nahi.
- Env na ho (laptop) to pehle jaisa local file storage:
  <mangasub>/storage (override MANGASUB_STORAGE), keys.json mode 0600.
API keys server-side hi rehti hain, browser ko kabhi wapas nahi milti.
"""
from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from models.schemas import DEFAULT_SETTINGS, clamp

_LOCK = threading.RLock()
_KV_CACHE: dict = {}
_BUCKET = "mangasub-files"


def _supabase_url() -> Optional[str]:
    url = (os.environ.get("SUPABASE_URL") or "").rstrip("/")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or ""
    return url if url and key else None


def remote_enabled() -> bool:
    return _supabase_url() is not None


def _remote_call(method: str, path: str, body=None, raw: Optional[bytes] = None,
                 content_type: Optional[str] = None, extra_headers: Optional[dict] = None):
    """Supabase REST/Storage call. Returns (status, parsed_json_or_bytes)."""
    base = _supabase_url()
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or ""
    data = raw if raw is not None else (
        json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("apikey", key)
    req.add_header("Authorization", "Bearer " + key)
    if data is not None:
        req.add_header("Content-Type", content_type or "application/json")
    for k, v in (extra_headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = resp.read()
            status = resp.status
    except urllib.error.HTTPError as exc:
        payload = exc.read()
        status = exc.code
    if content_type == "application/octet-stream" or path.startswith("/storage/v1/object/") and method == "GET":
        return status, payload
    try:
        return status, json.loads(payload.decode() or "null")
    except Exception:
        return status, payload


def _kv_get(key: str):
    if key in _KV_CACHE:
        return _KV_CACHE[key]
    q = urllib.parse.quote(key, safe="")
    status, data = _remote_call(
        "GET", f"/rest/v1/mangasub_kv?key=eq.{q}&select=value")
    if status != 200:
        raise RuntimeError(f"Supabase se data nahi mila (status {status}). Thodi der baad dobara try karo.")
    value = data[0]["value"] if isinstance(data, list) and data else None
    _KV_CACHE[key] = value
    return value


def _kv_set(key: str, value) -> None:
    status, _ = _remote_call(
        "POST", "/rest/v1/mangasub_kv",
        body={"key": key, "value": value, "updated_at": now_iso()},
        extra_headers={"Prefer": "resolution=merge-duplicates"})
    if status not in (200, 201, 204):
        raise RuntimeError(f"Supabase me save nahi hua (status {status}). Key/setting save nahi hui, dobara try karo.")
    _KV_CACHE[key] = value


def _kv_delete(key: str) -> None:
    q = urllib.parse.quote(key, safe="")
    status, _ = _remote_call("DELETE", f"/rest/v1/mangasub_kv?key=eq.{q}")
    if status not in (200, 204):
        raise RuntimeError(f"Supabase se delete nahi hua (status {status}).")
    _KV_CACHE.pop(key, None)


def _kv_keys(prefix: str):
    q = urllib.parse.quote(prefix + "*", safe="*")
    status, data = _remote_call(
        "GET", f"/rest/v1/mangasub_kv?key=like.{q}&select=key")
    if status != 200:
        raise RuntimeError(f"Supabase se list nahi mili (status {status}).")
    return sorted(row["key"] for row in data) if isinstance(data, list) else []


# ------------------------------------------------------------- encryption
def _fernet():
    from cryptography.fernet import Fernet
    secret = (os.environ.get("MANGASUB_ENCRYPTION_SECRET")
              or os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or "")
    digest = hashlib.sha256(secret.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _encrypt(text: str) -> str:
    return _fernet().encrypt(text.encode()).decode()


def _decrypt(token: str) -> Optional[str]:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except Exception:
        return None


def storage_root() -> Path:
    env = os.environ.get("MANGASUB_STORAGE")
    if env:
        root = Path(env)
    else:
        root = Path(__file__).resolve().parents[2] / "storage"
    root.mkdir(parents=True, exist_ok=True)
    (root / "projects").mkdir(parents=True, exist_ok=True)
    return root


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_write_json(path: Path, data: dict, mode: Optional[int] = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    if mode is not None:
        os.chmod(tmp, mode)
    os.replace(tmp, path)
    if mode is not None:
        os.chmod(path, mode)


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


# ---------------------------------------------------------------- settings
def get_settings() -> dict:
    with _LOCK:
        if remote_enabled():
            data = _kv_get("settings") or {}
        else:
            data = _read_json(storage_root() / "settings.json", {})
        merged = dict(DEFAULT_SETTINGS)
        if isinstance(data, dict):
            merged.update({k: v for k, v in data.items() if k in DEFAULT_SETTINGS})
        return _sanitize_settings(merged)


def _sanitize_settings(s: dict) -> dict:
    s = dict(s)
    if s.get("style") not in ("Natural", "Simple", "Casual", "Anime"):
        s["style"] = "Natural"
    if s.get("alignment") not in ("left", "center", "right"):
        s["alignment"] = "center"
    try:
        s["dpi"] = int(clamp(int(s.get("dpi", 200)), 200, 300))
    except Exception:
        s["dpi"] = 200
    try:
        s["font_size_pct"] = round(clamp(float(s.get("font_size_pct", 100)), 70, 110), 2)
    except Exception:
        s["font_size_pct"] = 100
    try:
        ct = float(s.get("confidence_threshold", 0.7))
        s["confidence_threshold"] = round(clamp(ct, 0, 100), 4)
    except Exception:
        s["confidence_threshold"] = 0.7
    s["font_family"] = str(s.get("font_family") or "DejaVu Sans")
    s["text_color"] = str(s.get("text_color") or "#111111")
    for k in ("preserve_sfx", "translate_sfx", "ocr_refine", "auto_translate",
              "manual_review", "rate_pacing", "use_bubble_detector",
              "use_inpaint_model"):
        s[k] = bool(s.get(k, DEFAULT_SETTINGS[k]))
    try:
        # 0 = auto; UI max 6 deta hai, usse zyada ek call me bharosa kam
        s["pages_per_call"] = int(clamp(int(s.get("pages_per_call", 0)), 0, 6))
    except Exception:
        s["pages_per_call"] = 0
    try:
        # 1024 se neeche chhota text miss hota hai — neeche clamp pakka
        s["gemini_image_px"] = int(clamp(int(s.get("gemini_image_px", 1280)), 1024, 2048))
    except Exception:
        s["gemini_image_px"] = 1280
    try:
        s["jpeg_quality"] = int(clamp(int(s.get("jpeg_quality", 80)), 50, 95))
    except Exception:
        s["jpeg_quality"] = 80
    return s


def save_settings(data: dict) -> dict:
    with _LOCK:
        merged = dict(DEFAULT_SETTINGS)
        merged.update({k: v for k, v in (data or {}).items() if k in DEFAULT_SETTINGS})
        clean = _sanitize_settings(merged)
        if remote_enabled():
            _kv_set("settings", clean)
        _atomic_write_json(storage_root() / "settings.json", clean)
        return clean


# ------------------------------------------------------------------- keys
def _keys_path() -> Path:
    return storage_root() / "keys.json"


def _read_keys() -> dict:
    if remote_enabled():
        data = _kv_get("keys") or {}
        if not isinstance(data, dict):
            data = {}
        slots = {}
        raw_slots = data.get("slots") if isinstance(data.get("slots"), dict) else {}
        for slot, entry in raw_slots.items():
            entry = dict(entry or {})
            enc = entry.pop("api_key_enc", None)
            if enc:
                entry["api_key"] = _decrypt(enc) or ""
            slots[slot] = entry
        return {"active_slot": data.get("active_slot"), "slots": slots}
    data = _read_json(_keys_path(), {})
    if not isinstance(data, dict):
        data = {}
    slots = data.get("slots") if isinstance(data.get("slots"), dict) else {}
    return {"active_slot": data.get("active_slot"), "slots": slots}


def _write_keys(data: dict) -> None:
    if remote_enabled():
        stored = {"active_slot": data.get("active_slot"), "slots": {}}
        for slot, entry in (data.get("slots") or {}).items():
            entry = dict(entry or {})
            plain = entry.pop("api_key", None)
            if plain:
                entry["api_key_enc"] = _encrypt(plain)
            stored["slots"][slot] = entry
        _kv_set("keys", stored)
        return
    _atomic_write_json(_keys_path(), data, mode=0o600)


def keys_public() -> dict:
    with _LOCK:
        data = _read_keys()
        active = data.get("active_slot")
        slots = []
        for slot in range(1, 6):
            entry = data["slots"].get(str(slot)) or {}
            key = entry.get("api_key") or ""
            slots.append({
                "slot": slot,
                "configured": bool(key),
                "masked": ("••••" + key[-4:]) if key else None,
                "active": active == slot,
                "model": entry.get("model") or None,
            })
        return {"slots": slots, "active_slot": active}


def set_key(slot: int, api_key: str) -> dict:
    with _LOCK:
        data = _read_keys()
        entry = data["slots"].get(str(slot)) or {}
        entry["api_key"] = api_key.strip()
        data["slots"][str(slot)] = entry
        if data.get("active_slot") is None:
            data["active_slot"] = slot
        _write_keys(data)
        return keys_public()


def delete_key(slot: int) -> dict:
    with _LOCK:
        data = _read_keys()
        data["slots"].pop(str(slot), None)
        if data.get("active_slot") == slot:
            data["active_slot"] = None
        _write_keys(data)
        return keys_public()


def activate_key(slot: int) -> Optional[dict]:
    """Returns public keys, or None if slot has no key."""
    with _LOCK:
        data = _read_keys()
        entry = data["slots"].get(str(slot)) or {}
        if not entry.get("api_key"):
            return None
        data["active_slot"] = slot
        _write_keys(data)
        return keys_public()


def set_model(slot: int, model: str) -> dict:
    with _LOCK:
        data = _read_keys()
        entry = data["slots"].get(str(slot)) or {}
        entry["model"] = model.strip() or None
        data["slots"][str(slot)] = entry
        _write_keys(data)
        return keys_public()


def get_key(slot: int) -> Optional[str]:
    with _LOCK:
        entry = _read_keys()["slots"].get(str(slot)) or {}
        return entry.get("api_key") or None


def get_active_key_and_model():
    """(slot, api_key, model) for the active slot; any may be None."""
    with _LOCK:
        data = _read_keys()
        slot = data.get("active_slot")
        if slot is None:
            return None, None, None
        entry = data["slots"].get(str(slot)) or {}
        return slot, entry.get("api_key") or None, entry.get("model") or None


# ---------------------------------------------------------------- projects
def project_dir(project_id: str) -> Path:
    # project_id is server-generated; still guard against traversal
    safe = "".join(c for c in str(project_id) if c.isalnum() or c in "-_")
    return storage_root() / "projects" / safe


def load_project(project_id: str) -> Optional[dict]:
    remote = None
    if remote_enabled():
        try:
            data = _kv_get(f"project:{project_id}")
            if isinstance(data, dict):
                remote = data
        except Exception:
            remote = None  # Supabase atke to local copy se kaam chalao
    path = project_dir(project_id) / "state.json"
    local = _read_json(path, None) if path.exists() else None
    if not isinstance(local, dict):
        local = None
    if remote is None:
        return local
    if local is None:
        return remote
    # Dono hon to naya wala (updated_at bada) — remote save fail hua ho
    # to local aage ho sakta hai, purana remote use peeche na kheeche.
    if str(local.get("updated_at") or "") > str(remote.get("updated_at") or ""):
        return local
    return remote


def save_project(project: dict) -> dict:
    """updated_at taaza karke save karo (yahi job heartbeat hai).

    Local pehle likho, fir Supabase: remote fail ho to bhi local state
    aur in-process cache taaza rahega. Remote error caller ko milega —
    processing use pakad kar job chalata rehta hai, API saaf batata hai.
    """
    with _LOCK:
        project["updated_at"] = now_iso()
        _atomic_write_json(project_dir(project["id"]) / "state.json", project)
        if remote_enabled():
            _KV_CACHE[f"project:{project['id']}"] = project
            _kv_set(f"project:{project['id']}", project)
        return project


def list_project_ids():
    ids = set()
    if remote_enabled():
        ids.update(k.split(":", 1)[1] for k in _kv_keys("project:"))
    base = storage_root() / "projects"
    if base.exists():
        ids.update(p.name for p in base.iterdir() if (p / "state.json").exists())
    return sorted(ids)


def delete_project_state(project_id: str) -> None:
    with _LOCK:
        delete_glossary(project_id)
        if remote_enabled():
            _kv_delete(f"project:{project_id}")
            paths = [f"{project_id}/original.pdf"]
            for sub in _SYNC_DIRS:
                paths += [f"{project_id}/{sub}/{name}"
                          for name in _list_remote(f"{project_id}/{sub}")]
            _remote_call("DELETE", f"/storage/v1/object/{_BUCKET}",
                         body={"prefixes": paths})


# --------------------------------------------------------- project files
# Original PDF + cleaned/translated page Supabase private bucket me rehte
# hain, taaki restart ke baad bhi project khule aur export bane. Page
# render/thumbnail original PDF se dobara ban jate hain, wo upload nahi.
_SYNC_DIRS = ("cleaned", "translated")


def _upload_file(local: Path, remote_path: str) -> None:
    ctype = mimetypes.guess_type(local.name)[0] or "application/octet-stream"
    status, _ = _remote_call(
        "POST", f"/storage/v1/object/{_BUCKET}/{remote_path}",
        raw=local.read_bytes(), content_type=ctype,
        extra_headers={"x-upsert": "true"})
    if status not in (200, 201):
        raise RuntimeError(f"File Supabase me save nahi hui: {local.name} (status {status}).")


def sync_project_files(project_id: str) -> None:
    """Local project files ko bucket me bhejo (remote band ho to kuch nahi)."""
    if not remote_enabled():
        return
    pdir = project_dir(project_id)
    original = pdir / "original.pdf"
    if original.exists():
        _upload_file(original, f"{project_id}/original.pdf")
    for sub in _SYNC_DIRS:
        folder = pdir / sub
        if folder.exists():
            for f in sorted(folder.glob("*.png")):
                _upload_file(f, f"{project_id}/{sub}/{f.name}")


def _download_file(remote_path: str, local: Path) -> bool:
    status, payload = _remote_call(
        "GET", f"/storage/v1/object/{_BUCKET}/{remote_path}",
        content_type="application/octet-stream")
    if status != 200 or not isinstance(payload, (bytes, bytearray)):
        return False
    local.parent.mkdir(parents=True, exist_ok=True)
    local.write_bytes(bytes(payload))
    return True


def _list_remote(prefix: str):
    status, data = _remote_call(
        "POST", f"/storage/v1/object/list/{_BUCKET}",
        body={"prefix": prefix, "limit": 1000})
    if status != 200 or not isinstance(data, list):
        return []
    return [row["name"] for row in data if row.get("name") and row.get("id")]


def sync_page_files(project_id: str, page_no: int) -> None:
    if not remote_enabled():
        return
    pdir = project_dir(project_id)
    for sub in _SYNC_DIRS:
        f = pdir / sub / f"page-{page_no:03d}.png"
        if f.exists():
            _upload_file(f, f"{project_id}/{sub}/{f.name}")


def ensure_project_files(project_id: str) -> None:
    """Restart ke baad local file gayab ho to bucket se wapas lao."""
    if not remote_enabled():
        return
    pdir = project_dir(project_id)
    if not (pdir / "original.pdf").exists():
        _download_file(f"{project_id}/original.pdf", pdir / "original.pdf")
    for sub in _SYNC_DIRS:
        for name in _list_remote(f"{project_id}/{sub}"):
            local = pdir / sub / name
            if not local.exists():
                _download_file(f"{project_id}/{sub}/{name}", local)


# ------------------------------------------------- glossary + page cache
# Dono Supabase kv (mangasub_kv) me rehte hain jab remote on ho, warna
# local file. Key wala encrypted system isse bilkul alag hai, chhua nahi.
_GLOSSARY_MAX = 200


def _safe_id(value: str) -> str:
    return "".join(c for c in str(value) if c.isalnum() or c in "-_") or "x"


def normalize_glossary_entries(raw) -> list:
    """Kisi bhi roop (text lines / list / map) ko [{source, target}] banao."""
    pairs = []
    if isinstance(raw, str):
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            for sep in ("=", "->", ":", "\t"):
                if sep in line:
                    src, _, tgt = line.partition(sep)
                    pairs.append((src, tgt))
                    break
    elif isinstance(raw, dict):
        # {"glossary": "..."} / {"entries": [...]} / seedha map
        if "entries" in raw or "glossary" in raw or "text" in raw:
            return normalize_glossary_entries(
                raw.get("entries") if raw.get("entries") is not None
                else raw.get("glossary", raw.get("text", "")))
        pairs = list(raw.items())
    elif isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, dict):
                src = (item.get("source") or item.get("original")
                       or item.get("english") or item.get("from")
                       or item.get("key") or "")
                tgt = (item.get("target") or item.get("translation")
                       or item.get("hinglish") or item.get("to")
                       or item.get("value") or "")
                pairs.append((src, tgt))
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                pairs.append((item[0], item[1]))
            elif isinstance(item, str):
                pairs.extend((e["source"], e["target"])
                             for e in normalize_glossary_entries(item))
    entries, seen = [], set()
    for src, tgt in pairs:
        src = str(src or "").strip()[:120]
        tgt = str(tgt or "").strip()[:200]
        if not src or not tgt:
            continue
        key = src.lower()
        if key in seen:  # pehla wala rakho, duplicate nahi
            continue
        seen.add(key)
        entries.append({"source": src, "target": tgt, "translation": tgt})
        if len(entries) >= _GLOSSARY_MAX:
            break
    return entries


def glossary_text(entries) -> str:
    return "\n".join(f"{e['source']} = {e['target']}"
                     for e in normalize_glossary_entries(entries))


def _glossary_path(project_id: str) -> Path:
    return storage_root() / "glossary" / f"{_safe_id(project_id)}.json"


def get_glossary(project_id: str) -> list:
    with _LOCK:
        if remote_enabled():
            data = _kv_get(f"glossary:{project_id}")
        else:
            data = _read_json(_glossary_path(project_id), None)
        if isinstance(data, dict):
            data = data.get("entries", data)
        return normalize_glossary_entries(data or [])


def save_glossary(project_id: str, raw) -> list:
    entries = normalize_glossary_entries(raw)
    with _LOCK:
        if remote_enabled():
            _kv_set(f"glossary:{project_id}", {"entries": entries})
        else:
            _atomic_write_json(_glossary_path(project_id), {"entries": entries})
    return entries


def merge_glossary(project_id: str, raw) -> list:
    """Naye naam jodo; pehle se hai to purana (user wala) hi rakho."""
    with _LOCK:
        current = get_glossary(project_id)
        have = {e["source"].lower() for e in current}
        merged = current + [e for e in normalize_glossary_entries(raw)
                            if e["source"].lower() not in have]
        return save_glossary(project_id, merged[:_GLOSSARY_MAX])


def update_glossary_entry(project_id: str, source: str, target: str) -> list:
    """Ek naam pakka badlo (region edit se). target khaali = entry hatao."""
    source = str(source or "").strip()
    target = str(target or "").strip()
    if not source:
        return get_glossary(project_id)
    with _LOCK:
        entries = [e for e in get_glossary(project_id)
                   if e["source"].lower() != source.lower()]
        if target:
            entries.append({"source": source, "target": target,
                            "translation": target})
        return save_glossary(project_id, entries)


def delete_glossary(project_id: str) -> None:
    with _LOCK:
        try:
            if remote_enabled():
                _kv_delete(f"glossary:{project_id}")
        except Exception:
            pass
        try:
            _glossary_path(project_id).unlink(missing_ok=True)
        except Exception:
            pass


def page_cache_key(image_sha256: str, model: str, style: str) -> str:
    """Cache pehchan: page image hash + model + style (prompt version sath)."""
    raw = f"v2|{image_sha256}|{(model or '').strip().lower()}|{style or 'Natural'}"
    return hashlib.sha256(raw.encode()).hexdigest()


def _cache_path(cache_key: str) -> Path:
    return storage_root() / "page_cache" / f"{_safe_id(cache_key)}.json"


def get_page_cache(cache_key: str):
    """Taiyaar regions ki list, ya None (cache miss)."""
    with _LOCK:
        if remote_enabled():
            data = _kv_get(f"pagecache:{cache_key}")
        else:
            data = _read_json(_cache_path(cache_key), None)
        if isinstance(data, dict) and isinstance(data.get("regions"), list):
            return data["regions"]
        return None


def set_page_cache(cache_key: str, regions: list, model: str = "",
                   style: str = "") -> None:
    value = {"regions": regions, "model": model, "style": style,
             "created_at": now_iso()}
    with _LOCK:
        if remote_enabled():
            _kv_set(f"pagecache:{cache_key}", value)
        else:
            _atomic_write_json(_cache_path(cache_key), value)


def clear_page_cache() -> int:
    """Saara page cache saaf karo. Kitni entry hati, wo ginti do."""
    cleared = 0
    with _LOCK:
        if remote_enabled():
            for key in _kv_keys("pagecache:"):
                _kv_delete(key)
                cleared += 1
        folder = storage_root() / "page_cache"
        if folder.exists():
            for f in folder.glob("*.json"):
                try:
                    f.unlink()
                    cleared += 1
                except Exception:
                    pass
    return cleared
