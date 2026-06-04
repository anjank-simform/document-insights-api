import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from app.cache import close_redis_connection, connect_to_redis, get_redis
from app.config import get_settings
from app.database import close_mongodb_connection, connect_to_mongodb, get_database
from app.logging_config import configure_logging
from app.routers import documents, health, users
from app.services.rate_limit import sync_counters_from_db
from app.worker.processor import DocumentWorker

configure_logging()
logger = logging.getLogger(__name__)
settings = get_settings()

_worker: DocumentWorker | None = None
_worker_task: asyncio.Task | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _worker, _worker_task

    await connect_to_mongodb()

    try:
        await connect_to_redis()
        redis = get_redis()
        if redis is not None:
            await sync_counters_from_db(get_database(), redis)
    except Exception as exc:
        logger.warning("Redis unavailable at startup, running in degraded mode: %s", exc)

    _worker = DocumentWorker(get_database(), get_redis())
    _worker_task = asyncio.create_task(_worker.start(), name="document-worker")
    logger.info("Application startup complete")

    yield

    if _worker is not None:
        _worker.stop()
    if _worker_task is not None:
        try:
            await asyncio.wait_for(_worker_task, timeout=10)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            logger.warning("Worker did not shut down cleanly")

    await close_redis_connection()
    await close_mongodb_connection()
    logger.info("Application shutdown complete")


app = FastAPI(
    title="Document Insights API",
    description=(
        "Accepts document text, processes it asynchronously, "
        "and returns structured summaries."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(documents.router)
app.include_router(users.router)
app.include_router(health.router)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled exception for %s %s", request.method, request.url)
    return JSONResponse(
        status_code=500,
        content={"detail": "An unexpected error occurred. Please try again later."},
    )
