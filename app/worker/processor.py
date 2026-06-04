import asyncio
import logging
import random
from datetime import datetime, timedelta, timezone
from typing import Optional

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import ReturnDocument
import redis.asyncio as aioredis

from app.config import get_settings
from app.services import content_cache, rate_limit

logger = logging.getLogger(__name__)
settings = get_settings()


def _build_mock_summary(content: str, title: str) -> dict:
    words = content.split()
    word_count = len(words)

    # Pull a few real sentences from the text so the summary looks grounded.
    raw_sentences = [s.strip() for s in content.replace("\n", " ").split(".") if len(s.strip()) > 30]
    key_points: list[str] = []
    if raw_sentences:
        indices = sorted({0, len(raw_sentences) // 2, len(raw_sentences) - 1})
        for i in indices:
            sentence = raw_sentences[i]
            key_points.append((sentence[:200] + "…") if len(sentence) > 200 else sentence + ".")
    if not key_points:
        key_points = [f"The document titled '{title}' spans {word_count} words."]

    avg_word_len = sum(len(w) for w in words) / max(word_count, 1)
    if avg_word_len < 4.5:
        sentiment = "conversational"
    elif avg_word_len < 6:
        sentiment = "neutral"
    else:
        sentiment = "analytical"

    topics = [w.lower() for w in title.split() if len(w) > 3][:4] or ["general"]

    return {
        "key_points": key_points[:3],
        "word_count": word_count,
        "reading_time_minutes": max(1, word_count // 200),
        "sentiment": sentiment,
        "topics": topics,
        "generated_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z",
    }


class DocumentWorker:
    def __init__(
        self,
        db: AsyncIOMotorDatabase,
        redis: Optional[aioredis.Redis],
    ) -> None:
        self._db = db
        self._redis = redis
        self._active: set[asyncio.Task] = set()
        self._running = False

    async def start(self) -> None:
        self._running = True
        logger.info("Document worker started")
        await self._loop()

    def stop(self) -> None:
        self._running = False
        logger.info("Document worker stopping")

    async def _loop(self) -> None:
        while self._running:
            try:
                if len(self._active) < settings.worker_max_concurrent:
                    doc = await self._claim_next()
                    if doc is not None:
                        task = asyncio.create_task(self._process(doc))
                        self._active.add(task)
                        task.add_done_callback(self._active.discard)
                        continue  # immediately try to claim another
                await asyncio.sleep(settings.worker_poll_interval_seconds)
            except asyncio.CancelledError:
                break
            except Exception:
                logger.exception("Unexpected error in worker loop — sleeping before retry")
                await asyncio.sleep(5)

        # Drain in-flight tasks on shutdown
        if self._active:
            logger.info("Waiting for %d in-flight tasks to finish", len(self._active))
            await asyncio.gather(*list(self._active), return_exceptions=True)

    async def _claim_next(self) -> Optional[dict]:
        """
        Atomically move a queued document to 'processing'.
        Skips documents whose retry backoff window has not yet elapsed.
        """
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        query = {
            "status": "queued",
            "$or": [
                {"next_retry_at": None},
                {"next_retry_at": {"$lte": now}},
            ],
        }
        update = {"$set": {"status": "processing", "updated_at": now}}
        return await self._db.documents.find_one_and_update(
            query,
            update,
            sort=[("created_at", 1)],
            return_document=ReturnDocument.AFTER,
        )

    async def _process(self, doc: dict) -> None:
        doc_id: ObjectId = doc["_id"]
        user_id: str = doc["user_id"]
        str_id = str(doc_id)

        delay = random.uniform(
            settings.worker_min_delay_seconds,
            settings.worker_max_delay_seconds,
        )
        logger.info("Processing document %s (simulated delay %.1fs)", str_id, delay)
        await asyncio.sleep(delay)

        if random.random() < settings.worker_failure_rate:
            await self._handle_failure(doc)
            return

        summary = _build_mock_summary(doc["content"], doc["title"])
        now = datetime.now(timezone.utc).replace(tzinfo=None)

        await self._db.documents.update_one(
            {"_id": doc_id},
            {
                "$set": {
                    "status": "completed",
                    "summary": summary,
                    "updated_at": now,
                }
            },
        )

        await content_cache.save_summary(doc["content_hash"], summary, self._redis)

        # Free up one slot in the user's rate-limit counter.
        await rate_limit.decrement(user_id, self._redis)

        logger.info("Document %s completed for user=%s", str_id, user_id)

    async def _handle_failure(self, doc: dict) -> None:
        doc_id: ObjectId = doc["_id"]
        user_id: str = doc["user_id"]
        str_id = str(doc_id)
        retry_count: int = doc.get("retry_count", 0) + 1

        if retry_count <= settings.worker_max_retries:
            backoff_seconds = (2 ** retry_count) * 30  # 60s, 120s, 240s
            next_retry_at = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=backoff_seconds)
            await self._db.documents.update_one(
                {"_id": doc_id},
                {
                    "$set": {
                        "status": "queued",
                        "retry_count": retry_count,
                        "next_retry_at": next_retry_at,
                        "updated_at": datetime.now(timezone.utc).replace(tzinfo=None),
                    }
                },
            )
            logger.warning(
                "Document %s failed (attempt %d/%d), retrying after %ds",
                str_id,
                retry_count,
                settings.worker_max_retries,
                backoff_seconds,
            )
        else:
            await self._db.documents.update_one(
                {"_id": doc_id},
                {"$set": {"status": "failed", "updated_at": datetime.now(timezone.utc).replace(tzinfo=None)}},
            )
            await rate_limit.decrement(user_id, self._redis)
            logger.error(
                "Document %s permanently failed after %d attempts", str_id, retry_count
            )
