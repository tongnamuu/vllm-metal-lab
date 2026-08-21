from __future__ import annotations

import os
from dataclasses import dataclass


def _positive_int(name: str, default: int) -> int:
    value = int(os.getenv(name, str(default)))
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


@dataclass(frozen=True)
class Settings:
    mongodb_uri: str
    mongodb_database: str
    vllm_base_url: str
    vllm_model: str
    compaction_trigger_messages: int
    compaction_batch_messages: int
    compaction_keep_recent_messages: int
    context_max_messages: int
    chat_lock_seconds: int
    vllm_timeout_seconds: int
    compaction_max_tokens: int

    @classmethod
    def from_env(cls) -> "Settings":
        settings = cls(
            mongodb_uri=os.getenv(
                "MONGODB_URI",
                "mongodb://vllm:vllm-local@127.0.0.1:27017/?authSource=admin",
            ),
            mongodb_database=os.getenv("MONGODB_DATABASE", "vllm_memory"),
            vllm_base_url=os.getenv("VLLM_BASE_URL", "http://127.0.0.1:8000/v1").rstrip("/"),
            vllm_model=os.getenv(
                "VLLM_MODEL", "mlx-community/Qwen3.5-9B-MLX-4bit"
            ),
            compaction_trigger_messages=_positive_int(
                "COMPACTION_TRIGGER_MESSAGES", 20
            ),
            compaction_batch_messages=_positive_int(
                "COMPACTION_BATCH_MESSAGES", 12
            ),
            compaction_keep_recent_messages=_positive_int(
                "COMPACTION_KEEP_RECENT_MESSAGES", 8
            ),
            context_max_messages=_positive_int("CONTEXT_MAX_MESSAGES", 24),
            chat_lock_seconds=_positive_int("CHAT_LOCK_SECONDS", 180),
            vllm_timeout_seconds=_positive_int("VLLM_TIMEOUT_SECONDS", 180),
            compaction_max_tokens=_positive_int("COMPACTION_MAX_TOKENS", 512),
        )
        if (
            settings.compaction_keep_recent_messages
            >= settings.compaction_trigger_messages
        ):
            raise ValueError(
                "COMPACTION_KEEP_RECENT_MESSAGES must be smaller than "
                "COMPACTION_TRIGGER_MESSAGES"
            )
        return settings
