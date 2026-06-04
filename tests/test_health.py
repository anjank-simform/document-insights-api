import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_health_returns_ok(client: AsyncClient):
    resp = await client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["mongodb"] == "ok"
    assert body["redis"] == "ok"
    assert body["status"] == "ok"
