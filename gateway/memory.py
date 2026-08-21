from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from gateway.config import Settings
from gateway.database import ConversationDatabase
from gateway.vllm_client import VLLMClient


class ConversationBusyError(RuntimeError):
    pass


@dataclass(frozen=True)
class CompactionResult:
    performed: bool
    compacted_messages: int = 0
    summary_version: int = 0
    error: str | None = None


class ConversationMemoryService:
    def __init__(
        self,
        database: ConversationDatabase,
        vllm: VLLMClient,
        settings: Settings,
    ) -> None:
        self.database = database
        self.vllm = vllm
        self.settings = settings

    async def chat(
        self,
        *,
        user_id: str,
        conversation_id: str,
        content: str,
        enable_thinking: bool,
        temperature: float,
        max_tokens: int,
    ) -> dict[str, Any]:
        conversation, lock_token = await self.database.acquire_conversation(
            user_id,
            conversation_id,
            self.settings.chat_lock_seconds,
        )
        if conversation is None:
            existing = await self.database.get_conversation(user_id, conversation_id)
            if existing is None:
                raise LookupError("conversation not found for this user")
            raise ConversationBusyError("conversation already has an active request")

        user_message: dict[str, Any] | None = None
        try:
            user_message = await self.database.append_message(
                user_id,
                conversation_id,
                "user",
                content,
                status="pending",
            )
            prompt_messages = await self._build_context(conversation_id)
            answer, usage = await self.vllm.chat(
                prompt_messages,
                enable_thinking=enable_thinking,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            await self.database.update_message_status(user_message["_id"], "complete")
            assistant_message = await self.database.append_message(
                user_id,
                conversation_id,
                "assistant",
                answer,
            )
            compaction = await self._compact_if_needed(user_id, conversation_id)
            return {
                "conversation_id": conversation_id,
                "message_id": assistant_message["_id"],
                "content": answer,
                "usage": usage,
                "compaction": compaction,
            }
        except Exception:
            if user_message is not None:
                await self.database.mark_message_error(
                    user_message["_id"], conversation_id
                )
            raise
        finally:
            await self.database.release_conversation(conversation_id, lock_token)

    async def _build_context(self, conversation_id: str) -> list[dict[str, str]]:
        conversation = await self.database.conversations.find_one(
            {"_id": conversation_id}
        )
        if conversation is None:
            raise LookupError("conversation not found")
        system_parts = [
            "당신은 사용자별 대화 기억을 활용하는 정확하고 친절한 AI 도우미입니다.",
            "제공된 기억과 최근 대화를 우선하며 사실을 지어내지 마세요.",
        ]
        summary = str(conversation.get("summary") or "").strip()
        if summary:
            system_parts.append(f"이전 대화의 압축 기억:\n{summary}")
        messages: list[dict[str, str]] = [
            {"role": "system", "content": "\n\n".join(system_parts)}
        ]
        recent = await self.database.context_messages(
            conversation_id, self.settings.context_max_messages
        )
        messages.extend(
            {"role": str(message["role"]), "content": str(message["content"])}
            for message in recent
        )
        return messages

    async def _compact_if_needed(
        self, user_id: str, conversation_id: str
    ) -> CompactionResult:
        conversation = await self.database.get_conversation(user_id, conversation_id)
        if conversation is None:
            return CompactionResult(performed=False)
        active_count = int(conversation.get("active_message_count", 0))
        if active_count < self.settings.compaction_trigger_messages:
            return CompactionResult(
                performed=False,
                summary_version=int(conversation.get("summary_version", 0)),
            )

        compact_count = min(
            self.settings.compaction_batch_messages,
            active_count - self.settings.compaction_keep_recent_messages,
        )
        if compact_count < 2:
            return CompactionResult(
                performed=False,
                summary_version=int(conversation.get("summary_version", 0)),
            )
        candidates = await self.database.messages_to_compact(
            conversation_id, compact_count
        )
        if len(candidates) < 2:
            return CompactionResult(performed=False)

        transcript = "\n".join(
            f"{str(message['role']).upper()}: {message['content']}"
            for message in candidates
        )
        previous_summary = str(conversation.get("summary") or "").strip()
        summary_messages = [
            {
                "role": "system",
                "content": (
                    "당신은 대화 기억 압축기입니다. 이름, 선호, 약속, 결정, 진행 중인 "
                    "작업과 중요한 사실을 보존해 한국어로 간결하게 요약하세요. "
                    "없는 사실은 만들지 말고 요약문만 출력하세요."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"기존 요약:\n{previous_summary or '(없음)'}\n\n"
                    f"새로 압축할 대화:\n{transcript}"
                ),
            },
        ]
        try:
            summary, _ = await self.vllm.chat(
                summary_messages,
                enable_thinking=False,
                temperature=0,
                max_tokens=self.settings.compaction_max_tokens,
            )
            version = await self.database.apply_compaction(
                conversation_id,
                [str(message["_id"]) for message in candidates],
                summary.strip(),
            )
            return CompactionResult(
                performed=True,
                compacted_messages=len(candidates),
                summary_version=version,
            )
        except Exception as exc:
            return CompactionResult(
                performed=False,
                summary_version=int(conversation.get("summary_version", 0)),
                error=str(exc),
            )
