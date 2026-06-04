from fastapi import APIRouter, Depends, HTTPException, status
from motor.motor_asyncio import AsyncIOMotorDatabase
import redis.asyncio as aioredis

from app.cache import get_redis
from app.database import get_database
from app.models.document import DocumentCreate, DocumentResponse, SubmitDocumentResponse
from app.services.document import TooManyActiveDocumentsError, get_by_id, submit

router = APIRouter(prefix="/documents", tags=["documents"])


def _get_db() -> AsyncIOMotorDatabase:
    return get_database()


def _get_redis() -> aioredis.Redis | None:
    return get_redis()


@router.post(
    "",
    response_model=SubmitDocumentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit a document for processing",
)
async def submit_document(
    payload: DocumentCreate,
    db: AsyncIOMotorDatabase = Depends(_get_db),
    redis: aioredis.Redis | None = Depends(_get_redis),
) -> SubmitDocumentResponse:
    try:
        result = await submit(payload, db, redis)
        return SubmitDocumentResponse(**result)
    except TooManyActiveDocumentsError:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                "You already have 3 documents queued or processing. "
                "Wait for one to finish before submitting another."
            ),
        )


@router.get(
    "/{document_id}",
    response_model=DocumentResponse,
    summary="Get document status and result",
)
async def get_document(
    document_id: str,
    db: AsyncIOMotorDatabase = Depends(_get_db),
) -> DocumentResponse:
    doc = await get_by_id(document_id, db)
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Document '{document_id}' not found.",
        )
    return doc
