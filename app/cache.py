import logging
import redis.asyncio as aioredis

from app.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

_redis: aioredis.Redis | None = None


async def connect_to_redis() -> None:
    global _redis
    client = aioredis.from_url(settings.redis_url, decode_responses=True)
    await client.ping()
    _redis = client
    logger.info("Connected to Redis")


async def close_redis_connection() -> None:
    global _redis
    if _redis is not None:
        await _redis.aclose()
        _redis = None
        logger.info("Redis connection closed")


def get_redis() -> aioredis.Redis | None:
    return _redis
