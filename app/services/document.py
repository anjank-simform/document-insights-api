import logging
from datetime import datetime, timezone
from typing import Optional

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
import redis.asyncio as aioredis

from app.models.document import (
    DocumentCreate,
    DocumentResponse,
    DocumentStatus,
    PaginatedDocumentsResponse,
    SummaryResult,
)
from app.services import content_cache, rate_limit

logger = logging.getLogger(__name__)


def _doc_to_response(doc: dict) -> DocumentResponse:
    summary = None
    if doc.get("summary"):
        summary = SummaryResult(**doc["summary"])
    return DocumentResponse(
        id=str(doc["_id"]),
        user_id=doc["user_id"],
        title=doc["title"],
        status=doc["status"],
        summary=summary,
        created_at=doc["created_at"],
        updated_at=doc["updated_at"],
    )


async def submit(
    payload: DocumentCreate,
    db: AsyncIOMotorDatabase,
    redis: Optional[aioredis.Redis],
) -> dict:
    content_hash = content_cache.compute_hash(payload.content)

    cached_summary = await content_cache.get(content_hash, redis)
    if cached_summary is not None:
        logger.info(
            "Cache hit for user=%s hash=%s — returning completed document immediately",
            payload.user_id,
            content_hash[:12],
        )
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        doc = {
            "user_id": payload.user_id,
            "title": payload.title,
            "content": payload.content,
            "content_hash": content_hash,
            "status": DocumentStatus.COMPLETED,
            "summary": cached_summary,
            "retry_count": 0,
            "next_retry_at": None,
            "created_at": now,
            "updated_at": now,
        }
        result = await db.documents.insert_one(doc)
        return {
            "document_id": str(result.inserted_id),
            "status": DocumentStatus.COMPLETED,
            "message": "Returned from cache — no processing needed.",
        }

    # Rate-limit check + atomic increment.
    allowed = await rate_limit.check_and_increment(payload.user_id, redis, db)
    if not allowed:
        raise TooManyActiveDocumentsError(payload.user_id)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    doc = {
        "user_id": payload.user_id,
        "title": payload.title,
        "content": payload.content,
        "content_hash": content_hash,
        "status": DocumentStatus.QUEUED,
        "summary": None,
        "retry_count": 0,
        "next_retry_at": None,
        "created_at": now,
        "updated_at": now,
    }
    result = await db.documents.insert_one(doc)
    logger.info("Document %s queued for user=%s", result.inserted_id, payload.user_id)

    return {
        "document_id": str(result.inserted_id),
        "status": DocumentStatus.QUEUED,
        "message": "Document queued for processing.",
    }


async def get_by_id(
    document_id: str, db: AsyncIOMotorDatabase
) -> Optional[DocumentResponse]:
    try:
        oid = ObjectId(document_id)
    except Exception:
        return None

    doc = await db.documents.find_one({"_id": oid})
    if doc is None:
        return None
    return _doc_to_response(doc)


async def list_for_user(
    user_id: str,
    page: int,
    page_size: int,
    status: Optional[DocumentStatus],
    db: AsyncIOMotorDatabase,
) -> PaginatedDocumentsResponse:
    query: dict = {"user_id": user_id}
    if status is not None:
        query["status"] = status

    total = await db.documents.count_documents(query)
    skip = (page - 1) * page_size
    cursor = (
        db.documents.find(query)
        .sort("created_at", -1)
        .skip(skip)
        .limit(page_size)
    )
    docs = [_doc_to_response(d) async for d in cursor]
    total_pages = max(1, -(-total // page_size))  # ceiling division

    return PaginatedDocumentsResponse(
        documents=docs,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


class TooManyActiveDocumentsError(Exception):
    def __init__(self, user_id: str) -> None:
        self.user_id = user_id
        super().__init__(f"User {user_id} has reached the active document limit")
