"""
Integration tests for document endpoints.

Requires MongoDB and Redis to be running (see conftest.py).
Worker delays are patched to 0s so 'completed' state is reachable quickly.
"""

import asyncio
import pytest
from httpx import AsyncClient


PAYLOAD = {
    "user_id": "user_001",
    "title": "Introduction to Async Processing",
    "content": (
        "Asynchronous processing allows systems to handle work in the background "
        "without blocking the caller. This document explores the core ideas behind "
        "task queues, worker pools, and back-pressure mechanisms. When a request "
        "arrives, it is persisted and handed off to a pool of workers. The caller "
        "polls for results rather than waiting inline. This pattern scales well "
        "because each component can be tuned independently."
    ),
}


# ─── Submit ──────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_submit_returns_201(client: AsyncClient):
    resp = await client.post("/documents", json=PAYLOAD)
    assert resp.status_code == 201
    body = resp.json()
    assert "document_id" in body
    assert body["status"] == "queued"


@pytest.mark.asyncio
async def test_submit_missing_field_returns_422(client: AsyncClient):
    resp = await client.post("/documents", json={"user_id": "u1", "title": "t"})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_submit_blank_content_returns_422(client: AsyncClient):
    resp = await client.post(
        "/documents",
        json={**PAYLOAD, "content": "   "},
    )
    assert resp.status_code == 422


# ─── Rate limiting ────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_rate_limit_blocks_fourth_document(client: AsyncClient):
    # Submit 3 documents — all should be accepted.
    for i in range(3):
        resp = await client.post(
            "/documents",
            json={**PAYLOAD, "title": f"Doc {i}", "content": f"Content number {i} " * 20},
        )
        assert resp.status_code == 201, f"Expected 201 on submission {i}, got {resp.status_code}"

    # The 4th must be rejected.
    resp = await client.post(
        "/documents",
        json={**PAYLOAD, "title": "One too many", "content": "Some new content here " * 20},
    )
    assert resp.status_code == 429


# ─── Content-based caching ───────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_duplicate_content_returns_completed_immediately(client: AsyncClient):
    # First submission goes through the normal queue.
    resp1 = await client.post("/documents", json=PAYLOAD)
    assert resp1.status_code == 201
    doc_id_1 = resp1.json()["document_id"]

    # Wait for the worker to finish (delays are 0 s in test mode).
    for _ in range(20):
        status_resp = await client.get(f"/documents/{doc_id_1}")
        if status_resp.json()["status"] in ("completed", "failed"):
            break
        await asyncio.sleep(0.2)

    assert status_resp.json()["status"] == "completed"

    # Second submission with the same content — must come back completed instantly.
    resp2 = await client.post("/documents", json={**PAYLOAD, "title": "Same content, new title"})
    assert resp2.status_code == 201
    assert resp2.json()["status"] == "completed"


# ─── Poll for status ──────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_document_returns_queued_then_completed(client: AsyncClient):
    resp = await client.post("/documents", json=PAYLOAD)
    doc_id = resp.json()["document_id"]

    # Poll until done (worker runs with 0 s delay in tests).
    final = None
    for _ in range(30):
        r = await client.get(f"/documents/{doc_id}")
        assert r.status_code == 200
        if r.json()["status"] in ("completed", "failed"):
            final = r.json()
            break
        await asyncio.sleep(0.1)

    assert final is not None, "Document never reached a terminal state"
    assert final["status"] == "completed"
    assert final["summary"] is not None
    assert "key_points" in final["summary"]
    assert "word_count" in final["summary"]


@pytest.mark.asyncio
async def test_get_nonexistent_document_returns_404(client: AsyncClient):
    resp = await client.get("/documents/000000000000000000000000")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_get_invalid_document_id_returns_404(client: AsyncClient):
    resp = await client.get("/documents/not-a-valid-object-id")
    assert resp.status_code == 404


# ─── List user documents ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_list_user_documents_pagination(client: AsyncClient):
    user_id = "pagination_user"
    # Submit 5 documents, retrying on 429 until the worker clears slots.
    # Worker delay is 0 s in tests, so this converges quickly.
    submitted = 0
    attempt = 0
    while submitted < 5:
        resp = await client.post(
            "/documents",
            json={
                "user_id": user_id,
                "title": f"Doc {attempt}",
                "content": f"Unique content block {attempt} " * 10,
            },
        )
        if resp.status_code == 201:
            submitted += 1
        else:
            await asyncio.sleep(0.05)
        attempt += 1

    resp = await client.get(f"/users/{user_id}/documents?page=1&page_size=3")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 5
    assert len(body["documents"]) == 3
    assert body["total_pages"] == 2
    assert body["page"] == 1


@pytest.mark.asyncio
async def test_list_user_documents_status_filter(client: AsyncClient):
    user_id = "filter_user"
    resp = await client.post(
        "/documents",
        json={"user_id": user_id, "title": "Filtered", "content": "Some content to filter on " * 5},
    )
    assert resp.status_code == 201

    # At minimum, the document should be in queued or processing state initially.
    queued_resp = await client.get(f"/users/{user_id}/documents?status=queued")
    processing_resp = await client.get(f"/users/{user_id}/documents?status=processing")
    active_count = queued_resp.json()["total"] + processing_resp.json()["total"]
    assert active_count >= 1


@pytest.mark.asyncio
async def test_list_unknown_user_returns_empty(client: AsyncClient):
    resp = await client.get("/users/nobody_here/documents")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 0
    assert body["documents"] == []
