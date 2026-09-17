from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from pymongo import ASCENDING, AsyncMongoClient, ReturnDocument, UpdateOne
from pymongo.operations import SearchIndexModel


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ConversationDatabase:
    def __init__(self, uri: str, database_name: str) -> None:
        self.client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(
            uri, tz_aware=True
        )
        self.database = self.client[database_name]
        self.users = self.database["users"]
        self.conversations = self.database["conversations"]
        self.messages = self.database["messages"]

    async def start(self) -> None:
        await self.database.command("ping")
        await self.users.create_index("created_at")
        await self.conversations.create_index(
            [("user_id", ASCENDING), ("updated_at", ASCENDING)]
        )
        await self.messages.create_index(
            [("conversation_id", ASCENDING), ("sequence", ASCENDING)],
            unique=True,
        )
        await self.messages.create_index(
            [
                ("conversation_id", ASCENDING),
                ("compacted_at", ASCENDING),
                ("status", ASCENDING),
            ]
        )

    async def close(self) -> None:
        await self.client.close()

    async def server_version(self) -> str:
        info = await self.database.command("buildInfo")
        return str(info["version"])

    async def create_user(self, display_name: str) -> dict[str, Any]:
        now = utc_now()
        document = {
            "_id": str(uuid4()),
            "display_name": display_name,
            "created_at": now,
        }
        await self.users.insert_one(document)
        return document

    async def get_user(self, user_id: str) -> dict[str, Any] | None:
        return await self.users.find_one({"_id": user_id})

    async def create_conversation(
        self, user_id: str, title: str
    ) -> dict[str, Any]:
        now = utc_now()
        document = {
            "_id": str(uuid4()),
            "user_id": user_id,
            "title": title,
            "summary": "",
            "summary_version": 0,
            "next_sequence": 0,
            "message_count": 0,
            "active_message_count": 0,
            "chat_lock": None,
            "chat_lock_expires_at": None,
            "created_at": now,
            "updated_at": now,
        }
        await self.conversations.insert_one(document)
        return document

    async def get_conversation(
        self, user_id: str, conversation_id: str
    ) -> dict[str, Any] | None:
        return await self.conversations.find_one(
            {"_id": conversation_id, "user_id": user_id}
        )

    async def acquire_conversation(
        self, user_id: str, conversation_id: str, lock_seconds: int
    ) -> tuple[dict[str, Any] | None, str]:
        now = utc_now()
        lock_token = str(uuid4())
        conversation = await self.conversations.find_one_and_update(
            {
                "_id": conversation_id,
                "user_id": user_id,
                "$or": [
                    {"chat_lock": None},
                    {"chat_lock_expires_at": {"$lte": now}},
                ],
            },
            {
                "$set": {
                    "chat_lock": lock_token,
                    "chat_lock_expires_at": now + timedelta(seconds=lock_seconds),
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        return conversation, lock_token

    async def release_conversation(
        self, conversation_id: str, lock_token: str
    ) -> None:
        await self.conversations.update_one(
            {"_id": conversation_id, "chat_lock": lock_token},
            {"$set": {"chat_lock": None, "chat_lock_expires_at": None}},
        )

    async def append_message(
        self,
        user_id: str,
        conversation_id: str,
        role: str,
        content: str,
        status: str = "complete",
        embedding: list[float] | None = None,
        embedding_model: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        conversation = await self.conversations.find_one_and_update(
            {"_id": conversation_id, "user_id": user_id},
            {
                "$inc": {
                    "next_sequence": 1,
                    "message_count": 1,
                    "active_message_count": 1,
                },
                "$set": {"updated_at": now},
            },
            return_document=ReturnDocument.AFTER,
        )
        if conversation is None:
            raise LookupError("conversation not found")
        document = {
            "_id": str(uuid4()),
            "user_id": user_id,
            "conversation_id": conversation_id,
            "sequence": conversation["next_sequence"],
            "role": role,
            "content": content,
            "status": status,
            "compacted_at": None,
            "created_at": now,
        }
        if embedding is not None and embedding_model is not None:
            document.update(
                {
                    "embedding": embedding,
                    "embedding_model": embedding_model,
                    "embedded_at": now,
                }
            )
        await self.messages.insert_one(document)
        return document

    async def update_message_status(self, message_id: str, status: str) -> None:
        await self.messages.update_one(
            {"_id": message_id}, {"$set": {"status": status}}
        )

    async def complete_message(
        self, message_id: str, embedding: list[float], embedding_model: str
    ) -> None:
        await self.messages.update_one(
            {"_id": message_id},
            {
                "$set": {
                    "status": "complete",
                    "embedding": embedding,
                    "embedding_model": embedding_model,
                    "embedded_at": utc_now(),
                }
            },
        )

    async def set_message_embeddings(
        self,
        documents: list[dict[str, Any]],
        embeddings: list[list[float]],
        embedding_model: str,
    ) -> int:
        if not documents:
            return 0
        now = utc_now()
        operations = [
            UpdateOne(
                {"_id": document["_id"]},
                {
                    "$set": {
                        "embedding": embedding,
                        "embedding_model": embedding_model,
                        "embedded_at": now,
                    }
                },
            )
            for document, embedding in zip(documents, embeddings, strict=True)
        ]
        result = await self.messages.bulk_write(operations)
        return int(result.modified_count)

    async def mark_message_error(
        self, message_id: str, conversation_id: str
    ) -> None:
        message = await self.messages.find_one_and_update(
            {"_id": message_id, "status": "pending"},
            {"$set": {"status": "error"}},
            return_document=ReturnDocument.AFTER,
        )
        if message is not None:
            await self.conversations.update_one(
                {"_id": conversation_id},
                {
                    "$inc": {"active_message_count": -1},
                    "$set": {"updated_at": utc_now()},
                },
            )

    async def context_messages(
        self, conversation_id: str, limit: int
    ) -> list[dict[str, Any]]:
        cursor = (
            self.messages.find(
                {
                    "conversation_id": conversation_id,
                    "compacted_at": None,
                    "status": {"$in": ["complete", "pending"]},
                }
            )
            .sort("sequence", -1)
            .limit(limit)
        )
        documents = await cursor.to_list(length=limit)
        documents.reverse()
        return documents

    async def messages_to_compact(
        self, conversation_id: str, count: int
    ) -> list[dict[str, Any]]:
        cursor = (
            self.messages.find(
                {
                    "conversation_id": conversation_id,
                    "compacted_at": None,
                    "status": "complete",
                }
            )
            .sort("sequence", ASCENDING)
            .limit(count)
        )
        return await cursor.to_list(length=count)

    async def messages_missing_embeddings(
        self, embedding_model: str, limit: int
    ) -> list[dict[str, Any]]:
        cursor = (
            self.messages.find(
                {
                    "status": "complete",
                    "$or": [
                        {"embedding": {"$exists": False}},
                        {"embedding_model": {"$ne": embedding_model}},
                    ],
                },
                {"content": 1},
            )
            .sort("created_at", ASCENDING)
            .limit(limit)
        )
        return await cursor.to_list(length=limit)

    async def ensure_vector_index(
        self,
        index_name: str,
        dimensions: int,
        timeout_seconds: int,
    ) -> None:
        definition = {
            "fields": [
                {
                    "type": "vector",
                    "path": "embedding",
                    "numDimensions": dimensions,
                    "similarity": "cosine",
                },
                {"type": "filter", "path": "user_id"},
                {"type": "filter", "path": "status"},
                {"type": "filter", "path": "embedding_model"},
                {"type": "filter", "path": "_id"},
            ]
        }
        index = await self._vector_index(index_name)
        if index is None:
            model = SearchIndexModel(
                definition=definition,
                name=index_name,
                type="vectorSearch",
            )
            await self.messages.create_search_index(model)
        else:
            actual = index.get("latestDefinition", {}).get("fields", [])
            if index.get("type") != "vectorSearch" or any(
                field not in actual for field in definition["fields"]
            ):
                raise ValueError(
                    f"vector index {index_name} has an incompatible definition; "
                    "use a new VECTOR_SEARCH_INDEX name or migrate the index"
                )

        for _ in range(timeout_seconds):
            status = await self.vector_index_status(index_name)
            if status == "READY":
                return
            if status in {"FAILED", "DOES_NOT_EXIST"}:
                raise RuntimeError(
                    f"vector search index {index_name} entered state {status}"
                )
            await asyncio.sleep(1)
        raise TimeoutError(
            f"vector search index {index_name} was not ready within "
            f"{timeout_seconds} seconds"
        )

    async def _vector_index(self, index_name: str) -> dict[str, Any] | None:
        cursor = await self.messages.list_search_indexes(index_name)
        indexes = await cursor.to_list(length=1)
        return indexes[0] if indexes else None

    async def vector_index_status(self, index_name: str) -> str:
        index = await self._vector_index(index_name)
        if index is None:
            return "MISSING"
        status = str(index.get("status", "UNKNOWN")).upper()
        if status == "READY" and not index.get("queryable", False):
            return "NOT_QUERYABLE"
        return status

    async def vector_search(
        self,
        *,
        user_id: str,
        query_vector: list[float],
        index_name: str,
        limit: int,
        num_candidates: int,
        min_score: float,
        embedding_model: str,
        exclude_message_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        filters: dict[str, Any] = {
            "user_id": user_id,
            "status": "complete",
            "embedding_model": embedding_model,
        }
        if exclude_message_ids:
            filters["_id"] = {"$nin": exclude_message_ids}
        pipeline = [
            {
                "$vectorSearch": {
                    "index": index_name,
                    "path": "embedding",
                    "queryVector": query_vector,
                    "numCandidates": max(num_candidates, limit),
                    "limit": limit,
                    "filter": filters,
                }
            },
            {
                "$project": {
                    "user_id": 1,
                    "conversation_id": 1,
                    "sequence": 1,
                    "role": 1,
                    "content": 1,
                    "created_at": 1,
                    "score": {"$meta": "vectorSearchScore"},
                }
            },
            {"$match": {"score": {"$gte": min_score}}},
        ]
        cursor = await self.messages.aggregate(pipeline)
        return await cursor.to_list(length=limit)

    async def apply_compaction(
        self,
        conversation_id: str,
        message_ids: list[str],
        summary: str,
    ) -> int:
        now = utc_now()
        result = await self.messages.update_many(
            {
                "_id": {"$in": message_ids},
                "conversation_id": conversation_id,
                "compacted_at": None,
            },
            {"$set": {"compacted_at": now}},
        )
        conversation = await self.conversations.find_one_and_update(
            {"_id": conversation_id},
            {
                "$set": {"summary": summary, "updated_at": now},
                "$inc": {
                    "summary_version": 1,
                    "active_message_count": -result.modified_count,
                },
            },
            return_document=ReturnDocument.AFTER,
        )
        if conversation is None:
            raise LookupError("conversation not found")
        return int(conversation["summary_version"])

    async def list_messages(
        self, conversation_id: str, include_compacted: bool
    ) -> list[dict[str, Any]]:
        query: dict[str, Any] = {"conversation_id": conversation_id}
        if not include_compacted:
            query["compacted_at"] = None
        cursor = self.messages.find(query).sort("sequence", ASCENDING)
        return await cursor.to_list(length=None)
