from __future__ import annotations

import os
from dataclasses import dataclass


def _positive_int(name: str, default: int) -> int:
    value = int(os.getenv(name, str(default)))
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _boolean(name: str, default: bool) -> bool:
    value = os.getenv(name, str(default)).strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean")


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
    vector_search_enabled: bool
    vector_search_index: str
    vector_search_limit: int
    vector_search_num_candidates: int
    vector_search_min_score: float
    vector_memory_max_chars: int
    vector_index_timeout_seconds: int
    vector_backfill_on_start: bool
    vector_backfill_batch_size: int
    embedding_model: str
    embedding_dimensions: int
    embedding_max_length: int

    @classmethod
    def from_env(cls) -> "Settings":
        settings = cls(
            mongodb_uri=os.getenv(
                "MONGODB_URI",
                "mongodb://vllm:vllm-local@127.0.0.1:27017/?authSource=admin&directConnection=true",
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
            vector_search_enabled=_boolean("VECTOR_SEARCH_ENABLED", True),
            vector_search_index=os.getenv(
                "VECTOR_SEARCH_INDEX", "message-memory-vector"
            ),
            vector_search_limit=_positive_int("VECTOR_SEARCH_LIMIT", 5),
            vector_search_num_candidates=_positive_int(
                "VECTOR_SEARCH_NUM_CANDIDATES", 100
            ),
            vector_search_min_score=float(
                os.getenv("VECTOR_SEARCH_MIN_SCORE", "0.72")
            ),
            vector_memory_max_chars=_positive_int(
                "VECTOR_MEMORY_MAX_CHARS", 1000
            ),
            vector_index_timeout_seconds=_positive_int(
                "VECTOR_INDEX_TIMEOUT_SECONDS", 120
            ),
            vector_backfill_on_start=_boolean("VECTOR_BACKFILL_ON_START", True),
            vector_backfill_batch_size=_positive_int(
                "VECTOR_BACKFILL_BATCH_SIZE", 32
            ),
            embedding_model=os.getenv(
                "EMBEDDING_MODEL", "intfloat/multilingual-e5-small"
            ),
            embedding_dimensions=_positive_int("EMBEDDING_DIMENSIONS", 384),
            embedding_max_length=_positive_int("EMBEDDING_MAX_LENGTH", 512),
        )
        if (
            settings.compaction_keep_recent_messages
            >= settings.compaction_trigger_messages
        ):
            raise ValueError(
                "COMPACTION_KEEP_RECENT_MESSAGES must be smaller than "
                "COMPACTION_TRIGGER_MESSAGES"
            )
        if settings.vector_search_num_candidates < settings.vector_search_limit:
            raise ValueError(
                "VECTOR_SEARCH_NUM_CANDIDATES must be greater than or equal to "
                "VECTOR_SEARCH_LIMIT"
            )
        if not 0 <= settings.vector_search_min_score <= 1:
            raise ValueError("VECTOR_SEARCH_MIN_SCORE must be between 0 and 1")
        return settings
