from fastapi import APIRouter, HTTPException

from models.schemas import ApiKeyIn, ModelIn
from services import storage, translator
from services.translator import GeminiError

router = APIRouter(tags=["keys"])


def _check_slot(slot: int):
    if slot < 1 or slot > 5:
        raise HTTPException(status_code=404, detail="Key slot 1 se 5 tak hi hai.")


@router.get("/api/keys")
def get_keys():
    return storage.keys_public()


@router.put("/api/keys/{slot}")
def put_key(slot: int, body: ApiKeyIn):
    _check_slot(slot)
    if not body.api_key.strip():
        raise HTTPException(status_code=400, detail="API key khaali hai.")
    return storage.set_key(slot, body.api_key)


@router.delete("/api/keys/{slot}")
def delete_key(slot: int):
    _check_slot(slot)
    return storage.delete_key(slot)


@router.post("/api/keys/{slot}/activate")
def activate_key(slot: int):
    _check_slot(slot)
    result = storage.activate_key(slot)
    if result is None:
        raise HTTPException(status_code=400,
                            detail="Is slot me key nahi hai, pehle key daalo.")
    return result


@router.put("/api/keys/{slot}/model")
def put_model(slot: int, body: ModelIn):
    _check_slot(slot)
    if not body.model.strip():
        raise HTTPException(status_code=400, detail="Model khaali hai.")
    return storage.set_model(slot, body.model)


@router.post("/api/keys/{slot}/test")
def test_key(slot: int):
    _check_slot(slot)
    api_key = storage.get_key(slot)
    if not api_key:
        return {"ok": False, "error": "Is slot me key nahi hai, pehle key daalo."}
    try:
        models = translator.list_models(api_key)
    except GeminiError as exc:
        return {"ok": False, "error": str(exc)}
    if not models:
        return {"ok": False,
                "error": "Key chal gayi lekin koi generateContent model nahi mila."}
    # Model pehle se chuna nahi hai to hi naya default set karo
    # (Flash-Lite = roz ka best, warna 3.8-flash). User ka chuna model
    # zabardasti kabhi mat badlo — test karne se slot/model nahi hilta.
    current = next((s["model"] for s in storage.keys_public()["slots"]
                    if s["slot"] == slot), None)
    recommended = translator.recommended_model(models)
    auto_set = None
    if not current and recommended:
        storage.set_model(slot, recommended)
        auto_set = recommended
    return {"ok": True, "models": models, "recommended": recommended,
            "auto_set_model": auto_set}
