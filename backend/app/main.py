"""FastAPI application entry point.

Run from the backend directory:
    uvicorn app.main:app --reload
"""

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.database.connection import SessionLocal
from app.services.licence_monitor_scheduler import configure_scheduler


@asynccontextmanager
async def lifespan(_: FastAPI):
    interval = int(os.getenv("RAG_LICENCE_MONITOR_INTERVAL_SECONDS", "0"))
    scheduler = configure_scheduler(SessionLocal, interval)
    scheduler.start()
    yield
    scheduler.stop()


app = FastAPI(
    title="Medicine Substitute Finder API",
    version="0.1.0",
    description="Medicine catalogue search API. Fuzzy search only finds "
                "catalogue entries; it does not establish clinical equivalence.",
    lifespan=lifespan,
)

# The React dev server runs on another origin.
_origins = os.getenv(
    "CORS_ALLOW_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in _origins.split(",") if origin.strip()],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

app.include_router(api_router)
