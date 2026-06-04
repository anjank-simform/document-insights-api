# Document Insights API

Accepts document text, processes it in the background, and returns a structured summary. Built with FastAPI, MongoDB, and Redis.

---

## Quick start

```bash
cp .env.example .env
docker compose up --build
```

API runs at `http://localhost:8000`. Swagger UI at `/docs`.

---

## API

| Method   | Path                           | Description                         |
| -------- | ------------------------------ | ----------------------------------- |
| `POST` | `/documents`                 | Submit a document for processing    |
| `GET`  | `/documents/{id}`            | Check status and get the summary    |
| `GET`  | `/users/{user_id}/documents` | List a user's documents (paginated) |
| `GET`  | `/health`                    | Check service health                |

### Submit a document

```bash
curl -X POST http://localhost:8000/documents \
  -H "Content-Type: application/json" \
  -d '{
    "user_id": "alice",
    "title": "Q3 Report",
    "content": "Revenue grew 12% year-over-year driven by..."
  }'
```

```json
{
  "document_id": "66a1b2c3d4e5f6a7b8c9d0e1",
  "status": "queued",
  "message": "Document queued for processing."
}
```

If the same content was submitted before, it comes back completed immediately (served from cache):

```json
{
  "document_id": "66a1b2c3d4e5f6a7b8c9d0e2",
  "status": "completed",
  "message": "Returned from cache — no processing needed."
}
```

If a user already has 3 active documents:

```
HTTP 429 Too Many Requests
```

### Poll for status

```bash
curl http://localhost:8000/documents/66a1b2c3d4e5f6a7b8c9d0e1
```

**Queued** — picked up by worker soon:

```json
{
  "id": "66a1b2c3d4e5f6a7b8c9d0e1",
  "user_id": "alice",
  "title": "Q3 Report",
  "status": "queued",
  "summary": null,
  "created_at": "2024-11-01T11:59:50Z",
  "updated_at": "2024-11-01T11:59:50Z"
}
```

**Processing** — worker is currently handling it:

```json
{
  "id": "66a1b2c3d4e5f6a7b8c9d0e1",
  "user_id": "alice",
  "title": "Q3 Report",
  "status": "processing",
  "summary": null,
  "created_at": "2024-11-01T11:59:50Z",
  "updated_at": "2024-11-01T11:59:55Z"
}
```

**Completed** — summary is ready:

```json
{
  "id": "66a1b2c3d4e5f6a7b8c9d0e1",
  "user_id": "alice",
  "title": "Q3 Report",
  "status": "completed",
  "summary": {
    "key_points": ["Revenue grew 12% year-over-year driven by strong enterprise sales."],
    "word_count": 42,
    "reading_time_minutes": 1,
    "sentiment": "analytical",
    "topics": ["report"],
    "generated_at": "2024-11-01T12:00:00Z"
  },
  "created_at": "2024-11-01T11:59:50Z",
  "updated_at": "2024-11-01T12:00:00Z"
}
```

**Failed** — exhausted all retries:

```json
{
  "id": "66a1b2c3d4e5f6a7b8c9d0e1",
  "user_id": "alice",
  "title": "Q3 Report",
  "status": "failed",
  "summary": null,
  "created_at": "2024-11-01T11:59:50Z",
  "updated_at": "2024-11-01T12:05:00Z"
}
```

### List user documents

```bash
curl "http://localhost:8000/users/alice/documents?page=1&page_size=10&status=completed"
```

---

## Running tests

MongoDB and Redis need to be running first:

```bash
docker compose up mongodb redis -d
pip install -r requirements.txt
pytest
```

Tests run against a separate `document_insights_test` database and flush Redis keys before each test, so nothing bleeds into real data.

---

## Design decisions

### Background worker

The worker runs as an `asyncio.Task` inside the same process, started at app startup. I kept it in-process to keep the setup simple one `docker compose up` and everything works. The worker uses `findOneAndUpdate` to claim documents atomically, so even if you ran multiple workers in parallel, each document would only be picked up once.

### Retry with exponential backoff

About 10% of jobs fail randomly. Instead of marking them as permanently failed right away, the worker retries up to `WORKER_MAX_RETRIES` times with increasing delays (60s, 120s, 240s). The `next_retry_at` field tells the worker when a document is eligible to be picked up again.

### Redis for two things

Redis handles two separate concerns, with different key prefixes:

- **Rate limiting** (`rl:active:{user_id}`): Tracks how many documents a user has in progress. Counter goes up on submit, down when the worker finishes. On startup, it syncs from MongoDB so a restart doesn't lose the count. Falls back to a MongoDB query if Redis is down.
- **Content caching** (`cache:summary:{sha256_hash}`): If the same content comes in again, the summary is returned immediately from Redis without queuing anything. TTL is 24 hours.

### MongoDB indexes

- `(user_id, status)` for listing a user's documents filtered by status
- `(user_id, created_at)` for sorted pagination
- `(status, next_retry_at, created_at)` for the worker's poll query
- `content_hash` for cache lookups

### Graceful Redis degradation

If Redis goes down, the service doesn't fail. Rate limiting falls back to a MongoDB count, caching is skipped. The `/health` endpoint will show `"degraded"` so you know something's wrong without the API going down.

---

## What I'd improve with more time

- **Separate worker process**: Running the worker in its own container (via Redis Streams or RabbitMQ) would let you scale it independently.
- **Dead-letter queue**: Right now failed documents just sit there. A separate collection for permanently failed docs would make it easier to inspect and reprocess them.
- **Metrics**: A `/metrics` endpoint for queue depth, processing latency, and failure rate would help a lot in production.
- **Time-window rate limit**: The current limit is based on concurrent active documents, not requests per minute. A sliding window limit would give more flexibility.
