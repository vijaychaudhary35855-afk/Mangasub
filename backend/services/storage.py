"""Filesystem storage: settings, API keys, project state.

Everything lives under <mangasub>/storage (override with MANGASUB_STORAGE).
API keys are stored server-side only, file mode 0600, never returned.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from models.schemas import DEFAULT_SETTINGS, clamp

_LOCK = threading.RLock()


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
        s["dpi"] = int(clamp(int(s.get("dpi", 250)), 200, 300))
    except Exception:
        s["dpi"] = 250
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
    for k in ("preserve_sfx", "auto_translate", "manual_review"):
        s[k] = bool(s.get(k, DEFAULT_SETTINGS[k]))
    return s


def save_settings(data: dict) -> dict:
    with _LOCK:
        merged = dict(DEFAULT_SETTINGS)
        merged.update({k: v for k, v in (data or {}).items() if k in DEFAULT_SETTINGS})
        clean = _sanitize_settings(merged)
        _atomic_write_json(storage_root() / "settings.json", clean)
        return clean


# ------------------------------------------------------------------- keys
def _keys_path() -> Path:
    return storage_root() / "keys.json"


def _read_keys() -> dict:
    data = _read_json(_keys_path(), {})
    if not isinstance(data, dict):
        data = {}
    slots = data.get("slots") if isinstance(data.get("slots"), dict) else {}
    return {"active_slot": data.get("active_slot"), "slots": slots}


def _write_keys(data: dict) -> None:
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
    path = project_dir(project_id) / "state.json"
    if not path.exists():
        return None
    data = _read_json(path, None)
    return data if isinstance(data, dict) else None


def save_project(project: dict) -> dict:
    with _LOCK:
        project["updated_at"] = now_iso()
        _atomic_write_json(project_dir(project["id"]) / "state.json", project)
        return project


def list_project_ids():
    base = storage_root() / "projects"
    if not base.exists():
        return []
    return sorted(p.name for p in base.iterdir() if (p / "state.json").exists())
