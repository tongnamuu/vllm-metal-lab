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
    conversation_response = await client.post(
        f"{BASE_URL}/api/users/{user_id}/conversations",
        json={"title": f"{display_name}의 테스트 대화"},
    )
    conversation_response.raise_for_status()
    return user_id, conversation_response.json()["conversation_id"]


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


async def main() -> None:
    async with httpx.AsyncClient(timeout=180) as client:
        health = (await client.get(f"{BASE_URL}/health")).json()
        print("MongoDB:", health["mongodb"]["version"])
        print("vLLM:", health["vllm"]["status"])

        user_a, conversation_a = await create_identity(client, "철수 사용자")
        user_b, conversation_b = await create_identity(client, "영희 사용자")

        await asyncio.gather(
            chat(client, user_a, conversation_a, "내 이름은 철수야. 기억해줘."),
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
