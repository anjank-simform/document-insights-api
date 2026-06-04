from typing import Optional

from fastapi import APIRouter, Depends, Query
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.database import get_database
from app.models.document import DocumentStatus, PaginatedDocumentsResponse
from app.services.document import list_for_user

router = APIRouter(prefix="/users", tags=["users"])


def _get_db() -> AsyncIOMotorDatabase:
    return get_database()


@router.get(
    "/{user_id}/documents",
    response_model=PaginatedDocumentsResponse,
    summary="List documents for a user",
)
async def list_user_documents(
    user_id: str,
    page: int = Query(default=1, ge=1, description="Page number (1-based)"),
    page_size: int = Query(default=20, ge=1, le=100, description="Results per page"),
    status: Optional[DocumentStatus] = Query(default=None, description="Filter by status"),
    db: AsyncIOMotorDatabase = Depends(_get_db),
) -> PaginatedDocumentsResponse:
    return await list_for_user(user_id, page, page_size, status, db)
