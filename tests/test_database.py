from __future__ import annotations

import unittest
from unittest.mock import AsyncMock
from typing import Any

from gateway.database import ConversationDatabase


class FakeCursor:
    def __init__(self, documents: list[dict[str, Any]]) -> None:
        self.documents = documents

    async def to_list(self, length: int | None = None) -> list[dict[str, Any]]:
        return self.documents[:length] if length is not None else self.documents


class FakeMessages:
    def __init__(self) -> None:
        self.pipeline: list[dict[str, Any]] | None = None

    async def aggregate(self, pipeline: list[dict[str, Any]]) -> FakeCursor:
        self.pipeline = pipeline
        return FakeCursor([{"_id": "memory-1", "score": 0.9}])


class ConversationDatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def test_vector_search_filters_by_user_and_completed_status(self) -> None:
        database = object.__new__(ConversationDatabase)
        messages = FakeMessages()
        database.messages = messages

        result = await database.vector_search(
            user_id="user-1",
            query_vector=[1.0, 0.0],
            index_name="message-memory-vector",
            limit=5,
            num_candidates=100,
            min_score=0.72,
            embedding_model="test/embeddings",
            exclude_message_ids=["recent-1"],
        )

        vector_stage = messages.pipeline[0]["$vectorSearch"]
        self.assertEqual(vector_stage["filter"]["user_id"], "user-1")
        self.assertEqual(vector_stage["filter"]["status"], "complete")
        self.assertEqual(vector_stage["filter"]["embedding_model"], "test/embeddings")
        self.assertEqual(vector_stage["filter"]["_id"], {"$nin": ["recent-1"]})
        self.assertEqual(messages.pipeline[-1], {"$match": {"score": {"$gte": 0.72}}})
        self.assertEqual(result[0]["_id"], "memory-1")

    async def test_index_requires_queryable_status(self) -> None:
        database = object.__new__(ConversationDatabase)
        database._vector_index = AsyncMock(return_value={"status": "READY", "queryable": False})
        self.assertEqual(await database.vector_index_status("memory"), "NOT_QUERYABLE")
        database._vector_index.return_value["queryable"] = True
        self.assertEqual(await database.vector_index_status("memory"), "READY")

    async def test_incompatible_index_is_not_overwritten(self) -> None:
        database = object.__new__(ConversationDatabase)
        database.messages = AsyncMock()
        database._vector_index = AsyncMock(return_value={
            "type": "vectorSearch", "latestDefinition": {"fields": []}
        })
        with self.assertRaisesRegex(ValueError, "incompatible definition"):
            await database.ensure_vector_index("memory", 384, 1)
        database.messages.create_search_index.assert_not_awaited()

    async def test_missing_index_is_created_with_all_filters(self) -> None:
        database = object.__new__(ConversationDatabase)
        database.messages = AsyncMock()
        database._vector_index = AsyncMock(return_value=None)
        database.vector_index_status = AsyncMock(return_value="READY")
        await database.ensure_vector_index("memory", 384, 1)
        model = database.messages.create_search_index.call_args.args[0]
        fields = model.document["definition"]["fields"]
        self.assertEqual({f["path"] for f in fields if f["type"] == "filter"}, {
            "user_id", "status", "embedding_model", "_id"
        })

    async def test_failed_index_stops_startup(self) -> None:
        database = object.__new__(ConversationDatabase)
        database.messages = AsyncMock()
        database._vector_index = AsyncMock(return_value=None)
        database.vector_index_status = AsyncMock(return_value="FAILED")
        with self.assertRaisesRegex(RuntimeError, "FAILED"):
            await database.ensure_vector_index("memory", 384, 1)


if __name__ == "__main__":
    unittest.main()
