"""MangaSub backend — run from backend dir:

    python -m uvicorn main:app --port 8000
"""
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api import keys_routes, projects_routes, settings_routes
from services import processing, runtime_guard, storage

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s")

app = FastAPI(title="MangaSub API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "https://mangasub.pages.dev",
    ],
    allow_origin_regex=r"https://[a-z0-9-]+\.mangasub\.pages\.dev",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition", "X-Translated-Pages",
                    "X-Total-Pages", "X-Translated", "X-MangaSub-Note"],
)

app.include_router(settings_routes.router)
app.include_router(keys_routes.router)
app.include_router(projects_routes.router)

# make sure storage dirs exist on startup
storage.storage_root()

# Restart par atka "processing" job khud resume ho: watchdog startup par
# turant check karta hai, fir har 2 minute. Done page skip hote hain.
runtime_guard.log_stage(
    f"backend start render={runtime_guard.is_render()} "
    f"finish_workers={processing._concurrency()}")
processing.start_watchdog()


if __name__ == "__main__":
    import os

    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
