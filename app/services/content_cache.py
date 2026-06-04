import hashlib
import json
import logging
from typing import Optional

import redis.asyncio as aioredis

from app.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

_KEY_PREFIX = "cache:summary:"


def compute_hash(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()


def _key(content_hash: str) -> str:
    return f"{_KEY_PREFIX}{content_hash}"


async def get(content_hash: str, redis: Optional[aioredis.Redis]) -> Optional[dict]:
    if redis is None:
        return None
    try:
        raw = await redis.get(_key(content_hash))
        if raw:
            logger.debug("Cache hit for hash %s", content_hash[:12])
            return json.loads(raw)
    except Exception as exc:
        logger.warning("Failed to read content cache: %s", exc)
    return None


async def save_summary(content_hash: str, summary: dict, redis: Optional[aioredis.Redis]) -> None:
    if redis is None:
        return
    try:
        await redis.set(
            _key(content_hash),
            json.dumps(summary),
            ex=settings.content_cache_ttl_seconds,
        )
        logger.debug("Cached summary for hash %s", content_hash[:12])
    except Exception as exc:
        logger.warning("Failed to write content cache: %s", exc)
