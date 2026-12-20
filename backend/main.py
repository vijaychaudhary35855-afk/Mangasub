"""MangaSub backend — run from backend dir:

    python -m uvicorn main:app --port 8000
"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api import keys_routes, projects_routes, settings_routes
from services import storage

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


if __name__ == "__main__":
    import os

    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
