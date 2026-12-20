"""Render/RAM guard + stage log — sab service ke liye ek jagah.

Render free = 512MB RAM. RENDER env dikhe to bhaari kaam serial rakho
(finish pool 1, RapidOCR 1 worker, MI-GAN default band) warna instance
restart ho jata hai aur job "processing" me atak jata hai.

Stage log me secret kabhi nahi: sirf project id, page number, model
naam aur samay. API key/payload log karna mana hai.
"""
from __future__ import annotations

import logging
import os

logger = logging.getLogger("mangasub")


def is_render() -> bool:
    """Render par chal rahe hain kya (Render ye env khud deta hai)."""
    return bool(os.environ.get("RENDER")
                or os.environ.get("RENDER_SERVICE_ID")
                or os.environ.get("RENDER_EXTERNAL_URL"))


def log_stage(message: str) -> None:
    logger.info(message)


def log_warn(message: str) -> None:
    logger.warning(message)
