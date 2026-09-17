from __future__ import annotations

import unittest
from dataclasses import replace
from typing import Any

from gateway.config import Settings
from gateway.memory import ConversationMemoryService


class FakeConversations:
    def __init__(self, conversation: dict[str, Any]) -> None:
        self.conversation = conversation

    async def find_one(self, _query: dict[str, Any]) -> dict[str, Any]:
        return self.conversation


class FakeDatabase:
    def __init__(self, active_count: int, summary: str = "") -> None:
        self.conversation = {
            "_id": "conversation-1",
            "user_id": "user-1",
            "summary": summary,
            "summary_version": 2 if summary else 0,
            "active_message_count": active_count,
        }
        self.conversations = FakeConversations(self.conversation)
        self.candidates = [
            {"_id": "m1", "role": "user", "content": "내 이름은 철수야"},
            {"_id": "m2", "role": "assistant", "content": "기억할게요"},
        ]
        self.applied: tuple[list[str], str] | None = None
        self.vector_candidates: list[dict[str, Any]] = []
        self.vector_request: dict[str, Any] = {}

    async def get_conversation(
        self, _user_id: str, _conversation_id: str
    ) -> dict[str, Any]:
        return self.conversation

    async def messages_to_compact(
        self, _conversation_id: str, count: int
    ) -> list[dict[str, Any]]:
        return self.candidates[:count]

    async def apply_compaction(
        self, _conversation_id: str, message_ids: list[str], summary: str
    ) -> int:
        self.applied = (message_ids, summary)
        return int(self.conversation["summary_version"]) + 1

    async def context_messages(
        self, _conversation_id: str, _limit: int
    ) -> list[dict[str, Any]]:
        return [
            {"_id": "recent-1", "role": "user", "content": "내 이름이 뭐지?"},
        ]

    async def vector_search(self, **_kwargs: Any) -> list[dict[str, Any]]:
        self.vector_request = _kwargs
        return self.vector_candidates


class FakeVLLM:
    def __init__(self) -> None:
        self.requests: list[list[dict[str, str]]] = []

    async def chat(
        self,
        messages: list[dict[str, str]],
        **_kwargs: Any,
    ) -> tuple[str, dict[str, int]]:
        self.requests.append(messages)
        return "사용자 이름은 철수이며 기존 약속을 유지한다.", {
            "total_tokens": 20
        }


class FakeEmbeddings:
    model_name = "test/embeddings"

    async def encode_query(self, _text: str) -> list[float]:
        return [1.0, 0.0]

    async def encode_passages(self, _texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0] for _ in _texts]


class ConversationMemoryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        base = Settings.from_env()
        self.settings = replace(
            base,
            compaction_trigger_messages=4,
            compaction_batch_messages=2,
            compaction_keep_recent_messages=2,
        )

    async def test_does_not_compact_below_threshold(self) -> None:
        database = FakeDatabase(active_count=3)
        service = ConversationMemoryService(database, FakeVLLM(), self.settings)

        result = await service._compact_if_needed("user-1", "conversation-1")

        self.assertFalse(result.performed)
        self.assertIsNone(database.applied)

    async def test_compacts_old_messages_and_increments_version(self) -> None:
        database = FakeDatabase(active_count=4, summary="기존 요약")
        vllm = FakeVLLM()
        service = ConversationMemoryService(database, vllm, self.settings)

        result = await service._compact_if_needed("user-1", "conversation-1")

        self.assertTrue(result.performed)
        self.assertEqual(result.compacted_messages, 2)
        self.assertEqual(result.summary_version, 3)
        self.assertEqual(database.applied[0], ["m1", "m2"])
        self.assertIn("기존 요약", vllm.requests[0][1]["content"])

    async def test_context_contains_summary_and_recent_messages(self) -> None:
        database = FakeDatabase(active_count=2, summary="사용자 이름은 철수")
        service = ConversationMemoryService(database, FakeVLLM(), self.settings)

        context, retrieved = await service._build_context(
            "user-1", "conversation-1"
        )

        self.assertIn("사용자 이름은 철수", context[0]["content"])
        self.assertEqual(context[-1]["content"], "내 이름이 뭐지?")

        self.assertEqual(database.vector_request, {})
        self.assertEqual(retrieved, [])

    async def test_context_contains_user_scoped_vector_memory(self) -> None:
        database = FakeDatabase(active_count=1)
        database.vector_candidates = [
            {
                "_id": "old-1",
                "conversation_id": "conversation-old",
                "role": "user",
                "content": "내가 좋아하는 음료는 유자차야.",
                "score": 0.91,
            },
            {
                "_id": "recent-1",
                "conversation_id": "conversation-1",
                "role": "user",
                "content": "내 이름이 뭐지?",
                "score": 0.90,
            },
        ]
        service = ConversationMemoryService(
            database, FakeVLLM(), self.settings, FakeEmbeddings()
        )

        context, retrieved = await service._build_context(
            "user-1",
            "conversation-1",
            query_embedding=[1.0, 0.0],
        )

        self.assertEqual([memory["_id"] for memory in retrieved], ["old-1"])
        self.assertIn("좋아하는 음료는 유자차", context[0]["content"])
        self.assertEqual(context[-1]["content"], "내 이름이 뭐지?")
        self.assertEqual(database.vector_request["user_id"], "user-1")
        self.assertEqual(database.vector_request["embedding_model"], "test/embeddings")
        self.assertEqual(database.vector_request["exclude_message_ids"], ["recent-1"])


if __name__ == "__main__":
    unittest.main()
