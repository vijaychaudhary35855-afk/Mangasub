"""Bubble detector: ogkalu comic-text-and-bubble-detector (INT8 ONNX).

Model page par teen cheezein alag pehchanta hai:
- ``bubble``      : baat wala gola / narration dabba / sign board ki seema
- ``text_bubble`` : bubble ke andar wala text
- ``text_free``   : khula text (SFX, drawing par likha) — panel_safe ise
                    default chhod deta hai (Japanese SFX niyam auto)

Niyam (Render free 512MB RAM, 0.1 CPU):
- Model pehli baar HuggingFace se download hokar cache hota hai
  (storage/models, na ho to /tmp). SHA-256 mila kar hi istemal hota hai.
- Ek samay par ek hi bhaari model: MODEL_LOCK detector, MI-GAN inpaint
  aur RapidOCR (ocr_boxes) teeno me saajha hai.
- RAM kam ho (cgroup/meminfo se nap kar) to model chalta hi nahi;
  panel_safe ka purana OpenCV contour wala rasta kaam sambhal leta hai.
- Download/load/inference fail ho to khaali list, kaam rukta nahi.
  Fail ke baad kuch der dobara koshish nahi (retry storm nahi).
- Band karna ho: Preferences me use_bubble_detector band, ya
  env MANGASUB_BUBBLE_DETECTOR=0. Default ON hai.

License: Apache-2.0 (ogkalu). Detail backend/models-licenses.txt me.
Nap (synthetic page 1200x1700, 1 thread, is machine par): model
11,120,765 bytes, load ~0.3s, per page ~0.6s, process peak RSS
~209MB (cv2 samet). Render 0.1 CPU par kai guna dheere hoga.
"""
from __future__ import annotations

import gc
import hashlib
import os
import threading
import time
import urllib.request
from pathlib import Path

# Ek samay par ek hi bhaari model (detector / MI-GAN / RapidOCR).
MODEL_LOCK = threading.Lock()

MODEL_NAME = "detector-v4-s_int8.onnx"
MODEL_URL = (
    "https://huggingface.co/ogkalu/comic-text-and-bubble-detector/resolve/"
    "16e8a622f91fabc6b5b65c96d32d1183f8843546/detector-v4-s_int8.onnx"
)
MODEL_BYTES = 11_120_765
MODEL_SHA256 = "5fe9e4f576e49d4e7e8b0e029d6d3cdc252abd4694113e1cae120e62c931ea79"
LABELS = ("bubble", "text_bubble", "text_free")

# Inference ke liye itni khaali RAM chahiye, warna fallback.
_MIN_FREE_MB = 170
# Model download ki kul seema; fail ho to is process me dobara try nahi
# (baar-baar download job ko atkati thi) — fallback se kaam chalega.
DOWNLOAD_TIMEOUT_S = 60.0
_RAM_RETRY_S = 60.0

_session = None
_download_failed = False   # download/load fail = is process me band
_ram_retry_after = 0.0     # RAM kam = thodi der baad fir dekh sakte hain
_last_error = ""
_download_failures = set()  # jin model ka download ek baar fail hua


# ---------------------------------------------------------------- cache/dir
def model_cache_dir() -> Path:
    """Pehli likhne layak jagah: env > storage/models > /tmp."""
    candidates = []
    env_dir = os.environ.get("MANGASUB_MODEL_DIR")
    if env_dir:
        candidates.append(Path(env_dir))
    storage_env = os.environ.get("MANGASUB_STORAGE")
    if storage_env:
        candidates.append(Path(storage_env) / "models")
    candidates.append(Path(__file__).resolve().parents[2] / "storage" / "models")
    candidates.append(Path("/tmp/mangasub-models"))
    for cand in candidates:
        try:
            cand.mkdir(parents=True, exist_ok=True)
            probe = cand / ".write-test"
            probe.write_text("ok")
            probe.unlink()
            return cand
        except Exception:
            continue
    return Path("/tmp/mangasub-models")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download_model(url: str, name: str, size: int, sha256: str) -> Path | None:
    """Cache me sahi file ho to wahi, warna download + hash mila kar rakho.

    Fail ho to None (caller fallback karega). Aadhi file kabhi istemal
    nahi hoti: .part me likh kar hash milne par hi naam badalta hai.
    """
    dest = model_cache_dir() / name
    try:
        if dest.is_file() and dest.stat().st_size == size and _sha256(dest) == sha256:
            return dest
    except Exception:
        pass
    if name in _download_failures:
        return None  # ek baar fail = is process me band, job na atke
    part = dest.with_suffix(dest.suffix + ".part")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "MangaSub/1.0"})
        h = hashlib.sha256()
        total = 0
        deadline = time.monotonic() + DOWNLOAD_TIMEOUT_S
        with urllib.request.urlopen(req, timeout=DOWNLOAD_TIMEOUT_S) as resp, open(part, "wb") as fh:
            while True:
                if time.monotonic() > deadline:
                    raise TimeoutError("model download 60s se zyada atka")
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                total += len(chunk)
                if total > size:  # ummeed se badi file = galat file
                    raise ValueError("model file size zyada")
                fh.write(chunk)
                h.update(chunk)
        if total != size or h.hexdigest() != sha256:
            raise ValueError("model hash/size nahi mila")
        os.replace(part, dest)
        return dest
    except Exception:
        _download_failures.add(name)
        try:
            part.unlink(missing_ok=True)
        except Exception:
            pass
        return None


# ---------------------------------------------------------------- RAM guard
def free_ram_mb() -> float | None:
    """Kitni RAM asal me khaali hai (cgroup limit pehle, fir meminfo)."""
    try:
        for base in (Path("/sys/fs/cgroup"), Path("/sys/fs/cgroup/memory")):
            limit_f = base / "memory.max"
            if not limit_f.is_file():
                limit_f = base / "memory.limit_in_bytes"
            cur_f = base / "memory.current"
            if not cur_f.is_file():
                cur_f = base / "memory.usage_in_bytes"
            if limit_f.is_file() and cur_f.is_file():
                raw = limit_f.read_text().strip()
                if raw != "max":
                    limit = int(raw)
                    if limit < (1 << 62):  # asal limit lagi hai
                        current = int(cur_f.read_text().strip())
                        # file cache wapas mil sakta hai, use khaali mano
                        try:
                            for line in (base / "memory.stat").read_text().splitlines():
                                if line.startswith("inactive_file "):
                                    current -= int(line.split()[1])
                                    break
                        except Exception:
                            pass
                        return max(0.0, (limit - current) / (1024 * 1024))
    except Exception:
        pass
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 1024.0
    except Exception:
        pass
    return None


def enough_ram(min_free_mb: float) -> bool:
    if os.environ.get("MANGASUB_FORCE_MODELS") == "1":
        return True
    free = free_ram_mb()
    return free is None or free >= min_free_mb


def make_session(path: Path):
    """Halki ORT session: 1 thread, arena band (RAM wapas mile)."""
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = max(1, int(os.environ.get("MANGASUB_MODEL_THREADS", "1")))
    opts.inter_op_num_threads = 1
    opts.enable_cpu_mem_arena = False
    opts.enable_mem_pattern = False
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_BASIC
    return ort.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"])


# ---------------------------------------------------------------- detector
def enabled(settings: dict | None) -> bool:
    if os.environ.get("MANGASUB_BUBBLE_DETECTOR", "1") == "0":
        return False
    # Render free 512MB par ONNX model + opencv/PIL instance restart
    # kar deta hai (20 Dec live saboot). Render par default band,
    # panel_safe OpenCV contour fallback chalega. Chalu karna ho to
    # env MANGASUB_BUBBLE_DETECTOR=1 pakka set karo.
    try:
        from services import runtime_guard as _rg
    except ImportError:
        _rg = None
    if (_rg is not None and _rg.is_render()
            and os.environ.get("MANGASUB_BUBBLE_DETECTOR") != "1"):
        return False
    return bool((settings or {}).get("use_bubble_detector", True))


def _get_session():
    global _session, _download_failed, _ram_retry_after, _last_error
    if _session is not None:
        return _session
    if _download_failed or time.monotonic() < _ram_retry_after:
        return None
    if not enough_ram(_MIN_FREE_MB):
        _ram_retry_after = time.monotonic() + _RAM_RETRY_S
        _last_error = "MemoryError: RAM kam hai, detector chhoda"
        return None
    try:
        path = download_model(MODEL_URL, MODEL_NAME, MODEL_BYTES, MODEL_SHA256)
        if path is None:
            raise IOError("detector model download nahi hua")
        _session = make_session(path)
        _last_error = ""
    except Exception as exc:  # kaam rukna nahi chahiye, fallback chalega
        _session = None
        _download_failed = True  # is process me dobara try nahi
        _last_error = f"{type(exc).__name__}: {exc}"
    return _session


def _iou(a, b) -> float:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def detect(image_path: Path, settings: dict | None = None) -> list:
    """Page par bubble/text boxes: [{label, score, bbox:[0-1000]}].

    Fail/band/RAM-kam par khaali list — panel_safe contour fallback karega.
    """
    if not enabled(settings):
        return []
    try:
        import cv2
        import numpy as np

        img = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
        if img is None:
            return []
        height, width = img.shape[:2]
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        del img
        # Chhoti image ko sirf detection ke liye 2x bada karo (akshar saaf
        # dikhein); box asal page ke hisaab se hi wapas aate hain.
        if max(width, height) < 640:
            rgb = cv2.resize(rgb, (width * 2, height * 2),
                             interpolation=cv2.INTER_CUBIC)
        small = cv2.resize(rgb, (640, 640), interpolation=cv2.INTER_AREA)
        del rgb
        x = small.astype("float32") / 255.0
        x = np.ascontiguousarray(x.transpose(2, 0, 1)[None])
        del small
        conf = float(os.environ.get("MANGASUB_BUBBLE_CONF", "0.4"))
        with MODEL_LOCK:  # ek samay par ek hi bhaari model
            session = _get_session()
            if session is None:
                return []
            labels, boxes, scores = session.run(None, {
                "images": x,
                "orig_target_sizes": np.array([[width, height]], dtype=np.int64),
            })
        del x
    except Exception:
        return []
    found = []
    for label_id, box, score in zip(labels[0], boxes[0], scores[0]):
        score = float(score)
        label_id = int(label_id)
        if score < conf or not (0 <= label_id < len(LABELS)):
            continue
        x1 = min(max(float(box[0]) / width * 1000, 0.0), 1000.0)
        y1 = min(max(float(box[1]) / height * 1000, 0.0), 1000.0)
        x2 = min(max(float(box[2]) / width * 1000, 0.0), 1000.0)
        y2 = min(max(float(box[3]) / height * 1000, 0.0), 1000.0)
        if x2 - x1 < 4 or y2 - y1 < 4:
            continue
        found.append({"label": LABELS[label_id], "score": round(score, 4),
                      "bbox": [round(x1, 2), round(y1, 2),
                               round(x2, 2), round(y2, 2)]})
    # Dohre box hatao: ek hi jagah do label aayein to zyada score wala rakho
    found.sort(key=lambda d: -d["score"])
    kept = []
    for item in found:
        if any(_iou(item["bbox"], other["bbox"]) > 0.85 for other in kept):
            continue
        if any(item["label"] == other["label"]
               and _iou(item["bbox"], other["bbox"]) > 0.6 for other in kept):
            continue
        kept.append(item)
    gc.collect()
    return kept


def status() -> dict:
    return {
        "enabled_env": os.environ.get("MANGASUB_BUBBLE_DETECTOR", "1") != "0",
        "loaded": _session is not None,
        "last_error": _last_error,
        "model": MODEL_NAME,
        "model_bytes": MODEL_BYTES,
        "free_ram_mb": free_ram_mb(),
    }
