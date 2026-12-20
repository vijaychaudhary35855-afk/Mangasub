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
