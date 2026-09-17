#!/usr/bin/env python3
from __future__ import annotations

import asyncio
import os

import httpx


BASE_URL = os.getenv("GATEWAY_BASE_URL", "http://127.0.0.1:8080")


async def create_identity(
    client: httpx.AsyncClient, display_name: str
) -> tuple[str, str]:
    user_response = await client.post(
        f"{BASE_URL}/api/users", json={"display_name": display_name}
    )
    user_response.raise_for_status()
    user_id = user_response.json()["user_id"]
    conversation_id = await create_conversation(client, user_id, display_name)
    return user_id, conversation_id


async def create_conversation(
    client: httpx.AsyncClient, user_id: str, title: str
) -> str:
    conversation_response = await client.post(
        f"{BASE_URL}/api/users/{user_id}/conversations",
        json={"title": f"{title}의 테스트 대화"},
    )
    conversation_response.raise_for_status()
    return conversation_response.json()["conversation_id"]


async def chat(
    client: httpx.AsyncClient, user_id: str, conversation_id: str, message: str
) -> dict:
    response = await client.post(
        f"{BASE_URL}/api/chat",
        json={
            "user_id": user_id,
            "conversation_id": conversation_id,
            "message": message,
            "enable_thinking": False,
            "temperature": 0,
            "max_tokens": 128,
        },
    )
    response.raise_for_status()
    return response.json()


async def wait_for_memory(
    client: httpx.AsyncClient, user_id: str, query: str, expected: str
) -> list[dict]:
    for _ in range(30):
        response = await client.post(
            f"{BASE_URL}/api/users/{user_id}/memory/search",
            json={"query": query, "limit": 5},
        )
        response.raise_for_status()
        memories = response.json()["memories"]
        if any(expected in memory["content"] for memory in memories):
            return memories
        await asyncio.sleep(1)
    raise AssertionError("vector search index did not return a memory in time")


async def main() -> None:
    async with httpx.AsyncClient(timeout=180) as client:
        health_response = await client.get(f"{BASE_URL}/health")
        health_response.raise_for_status()
        health = health_response.json()
        print("MongoDB:", health["mongodb"]["version"])
        print("vLLM:", health["vllm"]["status"])
        print("Vector Search:", health["vector_search"]["status"])
        assert health["vector_search"]["status"] == "ready", health
        assert health["status"] == "ok", health

        user_a, conversation_a = await create_identity(client, "철수 사용자")
        user_b, conversation_b = await create_identity(client, "영희 사용자")

        await asyncio.gather(
            chat(
                client,
                user_a,
                conversation_a,
                "내 이름은 철수야. 좋아하는 음료는 유자차야. 기억해줘.",
            ),
            chat(client, user_b, conversation_b, "내 이름은 영희야. 기억해줘."),
        )
        recall_a, recall_b = await asyncio.gather(
            chat(client, user_a, conversation_a, "내 이름이 뭐지? 한 단어로 답해줘."),
            chat(client, user_b, conversation_b, "내 이름이 뭐지? 한 단어로 답해줘."),
        )

        answer_a = recall_a["content"]
        answer_b = recall_b["content"]
        assert "철수" in answer_a and "영희" not in answer_a, answer_a
        assert "영희" in answer_b and "철수" not in answer_b, answer_b
        print("사용자 A 기억:", answer_a)
        print("사용자 B 기억:", answer_b)

        memories_a = await wait_for_memory(client, user_a, "좋아하는 음료", "유자차")
        assert any("유자차" in memory["content"] for memory in memories_a), memories_a
        memories_b_response = await client.post(
            f"{BASE_URL}/api/users/{user_b}/memory/search",
            json={"query": "좋아하는 음료", "limit": 5},
        )
        memories_b_response.raise_for_status()
        memories_b = memories_b_response.json()["memories"]
        assert all("유자차" not in memory["content"] for memory in memories_b), memories_b
        assert all(memory["conversation_id"] == conversation_b for memory in memories_b)
        denied = await client.get(
            f"{BASE_URL}/api/users/{user_b}/conversations/{conversation_a}"
        )
        assert denied.status_code == 404, denied.text

        conversation_a_second = await create_conversation(
            client, user_a, "철수의 두 번째 대화"
        )
        vector_recall = await chat(
            client,
            user_a,
            conversation_a_second,
            "내가 좋아한다고 말한 음료가 뭐였지? 한 단어로 답해줘.",
        )
        assert "유자차" in vector_recall["content"], vector_recall
        assert vector_recall["vector_search"]["retrieved_count"] >= 1, vector_recall
        assert vector_recall["vector_search"]["error"] is None, vector_recall
        assert all(
            memory["conversation_id"] == conversation_a
            for memory in vector_recall["vector_search"]["memories"]
        ), vector_recall
        print("다른 대화의 벡터 기억:", vector_recall["content"])

        trigger = health["memory"]["compaction_trigger_messages"]
        compaction_seen = bool(recall_a["compaction"]["performed"])
        turn = 0
        while not compaction_seen and turn < trigger:
            turn += 1
            result = await chat(
                client,
                user_a,
                conversation_a,
                f"압축 테스트 사실 {turn}: 숫자 {turn}을 기억해줘.",
            )
            compaction_seen = bool(result["compaction"]["performed"])
        assert compaction_seen, "compaction was not triggered"

        conversation_response = await client.get(
            f"{BASE_URL}/api/users/{user_a}/conversations/{conversation_a}"
        )
        conversation_response.raise_for_status()
        conversation = conversation_response.json()
        assert conversation["summary_version"] >= 1, conversation
        assert conversation["summary"], conversation

        messages_response = await client.get(
            f"{BASE_URL}/api/users/{user_a}/conversations/{conversation_a}/messages"
        )
        messages_response.raise_for_status()
        messages = messages_response.json()["messages"]
        assert any(message["compacted"] for message in messages), messages
        assert all(message["embedded"] for message in messages), messages

        after_compaction = await chat(
            client,
            user_a,
            conversation_a,
            "압축된 기억을 포함해서 내 이름이 무엇인지 한 단어로 답해줘.",
        )
        assert "철수" in after_compaction["content"], after_compaction
        print("압축 후 기억:", after_compaction["content"])
        print(
            "압축 결과:",
            f"summary_version={conversation['summary_version']}",
            f"전체 메시지={conversation['message_count']}",
            f"활성 메시지={conversation['active_message_count']}",
        )


if __name__ == "__main__":
    asyncio.run(main())
