"""Opt-in integration test; creates and drops only its own random database."""
from __future__ import annotations

import asyncio
import os
import unittest
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from gateway.config import Settings
from gateway.database import ConversationDatabase
from gateway.embeddings import LocalEmbeddingService
from gateway.memory import ConversationMemoryService
from gateway.vllm_client import VLLMClient


@unittest.skipUnless(
    os.getenv("RUN_MONGODB_VECTOR_TESTS") == "1",
    "set RUN_MONGODB_VECTOR_TESTS=1 with MongoDB Search running",
)
class VectorIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.settings = replace(
            Settings.from_env(),
            mongodb_database=f"vllm_vector_test_{uuid4().hex}",
            vector_search_enabled=True,
            vector_search_min_score=0,
        )
        self.database = ConversationDatabase(
            self.settings.mongodb_uri, self.settings.mongodb_database
        )
        # Register cleanup before any startup step can fail.
        self.addAsyncCleanup(self.database.close)
        self.addAsyncCleanup(
            self.database.client.drop_database, self.settings.mongodb_database
        )
        await self.database.start()
        await self.database.ensure_vector_index(
            self.settings.vector_search_index,
            self.settings.embedding_dimensions,
            self.settings.vector_index_timeout_seconds,
        )
        embeddings = LocalEmbeddingService(
            self.settings.embedding_model,
            self.settings.embedding_dimensions,
            self.settings.embedding_max_length,
            cache_dir=os.getenv("HF_HOME") or str(
                Path(__file__).resolve().parents[1] / ".cache/huggingface"
            ),
        )
        await embeddings.start()
        self.vllm = VLLMClient(
            self.settings.vllm_base_url, self.settings.vllm_model, 5
        )
        self.addAsyncCleanup(self.vllm.close)
        self.service = ConversationMemoryService(
            self.database, self.vllm, self.settings, embeddings
        )

    async def test_backfill_filters_and_compacted_memory(self) -> None:
        db, service = self.database, self.service
        user_a = await db.create_user("vector test A")
        user_b = await db.create_user("vector test B")
        conversation_a = await db.create_conversation(user_a["_id"], "A")
        conversation_b = await db.create_conversation(user_b["_id"], "B")
        message_a = await db.append_message(
            user_a["_id"], conversation_a["_id"], "user", "좋아하는 음료는 유자차야."
        )
        message_b = await db.append_message(
            user_b["_id"], conversation_b["_id"], "user", "좋아하는 음료는 보이차야."
        )
        self.assertEqual(await service.backfill_embeddings(), 2)
        self.assertEqual(await service.backfill_embeddings(), 0)
        stored = await db.messages.find_one({"_id": message_a["_id"]})
        self.assertEqual(len(stored["embedding"]), self.settings.embedding_dimensions)
        for status, model in [("pending", self.settings.embedding_model),
                              ("complete", "other/model")]:
            await db.append_message(
                user_a["_id"], conversation_a["_id"], "user", "검색에서 제외할 음료",
                status=status, embedding=stored["embedding"], embedding_model=model,
            )
        await db.apply_compaction(conversation_a["_id"], [message_a["_id"]], "유자차 선호")

        # Search indexing is eventually consistent; wait for both users' records.
        for _ in range(60):
            found_a = await service.search_memories(user_a["_id"], "좋아하는 음료")
            found_b = await service.search_memories(user_b["_id"], "좋아하는 음료")
            if found_a and found_b:
                break
            await asyncio.sleep(1)
        self.assertEqual([m["_id"] for m in found_a], [message_a["_id"]])
        self.assertEqual([m["_id"] for m in found_b], [message_b["_id"]])
        excluded = await db.vector_search(
            user_id=user_a["_id"], query_vector=stored["embedding"],
            index_name=self.settings.vector_search_index, limit=5,
            num_candidates=100, min_score=0,
            embedding_model=self.settings.embedding_model,
            exclude_message_ids=[message_a["_id"]],
        )
        self.assertEqual(excluded, [])


if __name__ == "__main__":
    unittest.main()
