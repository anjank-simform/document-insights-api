from fastapi import APIRouter
from motor.motor_asyncio import AsyncIOMotorDatabase
import redis.asyncio as aioredis

from app.cache import get_redis
from app.database import get_database

router = APIRouter(tags=["health"])


@router.get("/health", summary="Health check")
async def health_check() -> dict:
    result: dict = {"status": "ok", "mongodb": "unknown", "redis": "unknown"}

    db: AsyncIOMotorDatabase = get_database()
    try:
        await db.client.admin.command("ping")
        result["mongodb"] = "ok"
    except Exception as exc:
        result["mongodb"] = f"error: {exc}"
        result["status"] = "degraded"

    redis: aioredis.Redis | None = get_redis()
    if redis is None:
        result["redis"] = "not connected"
        result["status"] = "degraded"
    else:
        try:
            await redis.ping()
            result["redis"] = "ok"
        except Exception as exc:
            result["redis"] = f"error: {exc}"
            result["status"] = "degraded"

    return result
