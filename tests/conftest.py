"""
Integration test configuration.

httpx.AsyncClient with ASGITransport does NOT trigger FastAPI's lifespan
automatically, so we connect to MongoDB/Redis manually in the fixture and
set the same module-level globals that the lifespan would set. The worker
is also started manually so tests can wait for documents to be processed.

Run the dependencies before testing:
    # MongoDB and Redis must be running (they're already up on this machine)
    pytest
"""

import asyncio
import os

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

# Set env vars BEFORE anything from the app is imported so that
# pydantic-settings picks them up at Settings() construction time.
os.environ["MONGODB_URL"] = "mongodb://localhost:27017"
os.environ["MONGODB_DB"] = "document_insights_test"
os.environ["REDIS_URL"] = "redis://localhost:6379"
os.environ["WORKER_MIN_DELAY_SECONDS"] = "0"
os.environ["WORKER_MAX_DELAY_SECONDS"] = "0"
os.environ["WORKER_FAILURE_RATE"] = "0"
os.environ["WORKER_MAX_RETRIES"] = "0"
os.environ["LOG_LEVEL"] = "WARNING"

# These imports must come AFTER the env vars are set.
from app.cache import close_redis_connection, connect_to_redis, get_redis  # noqa: E402
from app.database import (  # noqa: E402
    close_mongodb_connection,
    connect_to_mongodb,
    get_database,
)
from app.main import app  # noqa: E402
from app.services.rate_limit import sync_counters_from_db  # noqa: E402
from app.worker.processor import DocumentWorker  # noqa: E402


@pytest_asyncio.fixture
async def client():
    """
    Per-test fixture that:
      1. Connects to MongoDB and Redis (sets the module-level globals that
         the FastAPI routers use via get_database() / get_redis()).
      2. Drops the test collection and flushes rate-limit / cache keys so
         every test starts from a clean slate.
      3. Starts the background worker so documents actually get processed.
      4. Yields an httpx.AsyncClient pointed at the ASGI app.
      5. Shuts the worker down and disconnects everything on teardown.
    """
    await connect_to_mongodb()

    try:
        await connect_to_redis()
    except Exception as exc:
        print(f"[conftest] Redis not available, tests will run without it: {exc}")

    db = get_database()
    redis = get_redis()

    # Clean state before each test.
    await db.documents.drop()
    if redis is not None:
        for key in await redis.keys("rl:active:*"):
            await redis.delete(key)
        for key in await redis.keys("cache:summary:*"):
            await redis.delete(key)
        await sync_counters_from_db(db, redis)

    # Start the worker so processing tests don't time out.
    worker = DocumentWorker(db, redis)
    worker_task = asyncio.create_task(worker.start())

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        yield ac

    # Teardown — stop worker, disconnect.
    worker.stop()
    try:
        await asyncio.wait_for(worker_task, timeout=5.0)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        worker_task.cancel()

    await close_redis_connection()
    await close_mongodb_connection()
