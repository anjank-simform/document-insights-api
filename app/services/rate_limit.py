import logging
from typing import Optional

import redis.asyncio as aioredis
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

_KEY_PREFIX = "rl:active:"


def _key(user_id: str) -> str:
    return f"{_KEY_PREFIX}{user_id}"


async def sync_counters_from_db(db: AsyncIOMotorDatabase, redis: aioredis.Redis) -> None:
    """Called on startup to make Redis counters consistent with MongoDB state."""
    pipeline = [
        {"$match": {"status": {"$in": ["queued", "processing"]}}},
        {"$group": {"_id": "$user_id", "count": {"$sum": 1}}},
    ]
    async for doc in db.documents.aggregate(pipeline):
        await redis.set(_key(doc["_id"]), doc["count"], ex=settings.rate_limit_key_ttl_seconds)
    logger.info("Rate-limit counters synced from MongoDB")


async def check_and_increment(
    user_id: str,
    redis: Optional[aioredis.Redis],
    db: AsyncIOMotorDatabase,
) -> bool:
    """
    Returns True if the request is allowed and the counter was incremented.
    Returns False if the user has hit the active-document limit.
    Falls back to a MongoDB count when Redis is unavailable.
    """
    if redis is not None:
        try:
            key = _key(user_id)
            cur = int(await redis.get(key) or 0)
            if cur >= settings.rate_limit_max_active:
                return False
            await redis.incr(key)
            await redis.expire(key, settings.rate_limit_key_ttl_seconds)
            return True
        except Exception as exc:
            logger.warning("Redis unavailable for rate-limit check, falling back to MongoDB: %s", exc)

    # MongoDB fallback - not perfectly atomic under concurrent load, but acceptable
    # when Redis is temporarily down.
    count = await db.documents.count_documents(
        {"user_id": user_id, "status": {"$in": ["queued", "processing"]}}
    )
    return count < settings.rate_limit_max_active


async def decrement(user_id: str, redis: Optional[aioredis.Redis]) -> None:
    """Decrement after a document reaches a terminal state (completed / failed)."""
    if redis is None:
        return
    try:
        key = _key(user_id)
        # DECR can go negative if the server restarted mid-run, so clamp at 0.
        cur = await redis.get(key)
        if cur and int(cur) > 0:
            await redis.decr(key)
    except Exception as exc:
        logger.warning("Failed to decrement rate-limit counter for user %s: %s", user_id, exc)
