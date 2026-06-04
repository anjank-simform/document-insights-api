import logging
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

from app.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

_client: AsyncIOMotorClient | None = None


async def connect_to_mongodb() -> None:
    global _client
    _client = AsyncIOMotorClient(settings.mongodb_url)
    # Verify the connection is alive before proceeding
    await _client.admin.command("ping")
    db = _client[settings.mongodb_db]
    await _create_indexes(db)
    logger.info("Connected to MongoDB and indexes verified")


async def close_mongodb_connection() -> None:
    global _client
    if _client is not None:
        _client.close()
        _client = None
        logger.info("MongoDB connection closed")


def get_database() -> AsyncIOMotorDatabase:
    if _client is None:
        raise RuntimeError("MongoDB client is not initialized")
    return _client[settings.mongodb_db]


async def _create_indexes(db: AsyncIOMotorDatabase) -> None:
    await db.documents.create_index([("user_id", 1), ("status", 1)])
    await db.documents.create_index([("user_id", 1), ("created_at", -1)])
    await db.documents.create_index([("status", 1), ("next_retry_at", 1), ("created_at", 1)])
    await db.documents.create_index("content_hash")
