from fastapi import APIRouter

from models.schemas import SettingsIn
from services import storage

router = APIRouter(tags=["settings"])


@router.get("/api/health")
def health():
    return {"ok": True,
            "storage": "supabase" if storage.remote_enabled() else "local"}


@router.get("/api/settings")
def get_settings():
    return storage.get_settings()


@router.put("/api/settings")
def put_settings(body: SettingsIn):
    return storage.save_settings(body.model_dump())


@router.post("/api/cache/clear")
def clear_cache():
    """Page cache saaf karo — project/page nahi mitenge, sirf dobara-use
    wala taiyaar regions cache mitega."""
    cleared = storage.clear_page_cache()
    return {"ok": True, "cleared": cleared,
            "message": f"Cache saaf ho gaya ({cleared} page cache hate). "
                       "Project aur ho gaye page waise ke waise hain."}
