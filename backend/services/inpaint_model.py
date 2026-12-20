"""MI-GAN inpaint model: drawing/screentone par wala text saaf karo.

Saade (ek-rang) bubble me image_cleaner seedha background rang bharta
hai — model wahan chalta hi nahi. Model sirf textured hisse par,
chhote crop (zyada se zyada 512px) me chalta hai, aur cleaner model ke
pixel sirf mask ke andar hi lagata hai: mask ke bahar drawing/panel
border ko model chhu bhi nahi sakta.

Niyam (Render free 512MB RAM, 0.1 CPU):
- Model pehli baar HuggingFace (clickup/migan-onnx) se download hokar
  cache hota hai, SHA-256 mila kar hi istemal hota hai.
- Ek samay par ek hi bhaari model (bubble_detector.MODEL_LOCK saajha).
- MI-GAN bhaari hai: nap kar dekha, 1 thread par per crop ~8s aur
  process peak RSS ~442MB (cv2 samet, is machine par). Isliye RAM
  guard sakht hai — khaali RAM kam ho to model chalta hi nahi aur
  image_cleaner OpenCV inpaint fallback karta hai. Render free par
  aksar yahi hoga; laptop par model chalega. Ye imaandaari wali baat
  hai, chhupayi nahi gayi.
- Download/load/inference fail ho to None, kaam rukta nahi.
- Band karna ho: env MANGASUB_INPAINT_MODEL=0 ya settings me
  use_inpaint_model band. Default ON hai (RAM guard faisla karega).

License: MIT (Picsart AI Research MI-GAN). Detail
backend/models-licenses.txt me.
"""
from __future__ import annotations

import gc
import os
import time

try:
    from services import bubble_detector
except ImportError:  # seedha module ke roop me chale to
    import bubble_detector  # type: ignore

MODEL_NAME = "migan_pipeline_v2.onnx"
MODEL_URL = "https://huggingface.co/clickup/migan-onnx/resolve/main/migan_pipeline_v2.onnx"
MODEL_BYTES = 28_079_181
MODEL_SHA256 = "6f1f3530a1a2324b19752018ce756088b07973cda8d7d890034ace5c8a48c40b"

# MI-GAN inference peak bada hai; itni khaali RAM na ho to fallback.
_MIN_FREE_MB = float(os.environ.get("MANGASUB_INPAINT_MIN_FREE_MB", "380"))
_FAIL_COOLDOWN_S = 600.0
_MAX_CROP_PX = 512

_session = None
_failed_until = 0.0
_last_error = ""


def enabled(settings: dict | None = None) -> bool:
    if os.environ.get("MANGASUB_INPAINT_MODEL", "1") == "0":
        return False
    return bool((settings or {}).get("use_inpaint_model", True))


def _get_session():
    global _session, _failed_until, _last_error
    if _session is not None:
        return _session
    if time.monotonic() < _failed_until:
        return None
    try:
        if not bubble_detector.enough_ram(_MIN_FREE_MB):
            raise MemoryError("RAM kam hai, MI-GAN chhoda, OpenCV fallback")
        path = bubble_detector.download_model(
            MODEL_URL, MODEL_NAME, MODEL_BYTES, MODEL_SHA256)
        if path is None:
            raise IOError("MI-GAN model download nahi hua")
        _session = bubble_detector.make_session(path)
        _last_error = ""
    except Exception as exc:
        _session = None
        _failed_until = time.monotonic() + _FAIL_COOLDOWN_S
        _last_error = f"{type(exc).__name__}: {exc}"
    return _session


def inpaint_crop(crop_bgr, mask_fill, settings: dict | None = None):
    """Ek crop par MI-GAN chalao. mask_fill: 255 = bharna hai (akshar).

    Wapas wahi size ka BGR crop, ya None (fail/band/RAM-kam) — caller
    OpenCV inpaint fallback karega. Crop 512px se bada ho to chhota
    karke model chalega aur result asal size par wapas aayega.
    """
    if not enabled(settings):
        return None
    try:
        import cv2
        import numpy as np

        height, width = crop_bgr.shape[:2]
        if height < 8 or width < 8 or not mask_fill.any():
            return None
        # Bahut bada hissa bharna ho to model drawing gadbad kar sakta hai
        if float((mask_fill > 0).mean()) > 0.35:
            return None
        scale = 1.0
        work_img, work_mask = crop_bgr, mask_fill
        if max(height, width) > _MAX_CROP_PX:
            scale = _MAX_CROP_PX / float(max(height, width))
            size = (max(8, int(width * scale)), max(8, int(height * scale)))
            work_img = cv2.resize(crop_bgr, size, interpolation=cv2.INTER_AREA)
            work_mask = cv2.resize(mask_fill, size, interpolation=cv2.INTER_NEAREST)
        rgb = cv2.cvtColor(work_img, cv2.COLOR_BGR2RGB)
        # MI-GAN mask ulta hai: 255 = rakho, 0 = bharo
        keep = np.where(work_mask > 0, 0, 255).astype(np.uint8)
        with bubble_detector.MODEL_LOCK:  # ek samay par ek hi bhaari model
            session = _get_session()
            if session is None:
                return None
            out = session.run(None, {
                "image": np.ascontiguousarray(rgb.transpose(2, 0, 1)[None]),
                "mask": keep[None, None],
            })[0]
        result = cv2.cvtColor(out[0].transpose(1, 2, 0), cv2.COLOR_RGB2BGR)
        if scale != 1.0:
            result = cv2.resize(result, (width, height),
                                interpolation=cv2.INTER_LINEAR)
        gc.collect()
        return result
    except Exception:
        return None


def status() -> dict:
    return {
        "enabled_env": os.environ.get("MANGASUB_INPAINT_MODEL", "1") != "0",
        "loaded": _session is not None,
        "last_error": _last_error,
        "model": MODEL_NAME,
        "model_bytes": MODEL_BYTES,
        "min_free_mb": _MIN_FREE_MB,
        "free_ram_mb": bubble_detector.free_ram_mb(),
    }
