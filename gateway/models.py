from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class CreateUserRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=100)


class UserResponse(BaseModel):
    user_id: str
    display_name: str
    created_at: datetime


class CreateConversationRequest(BaseModel):
    title: str = Field(default="새 대화", min_length=1, max_length=200)


class ConversationResponse(BaseModel):
    conversation_id: str
    user_id: str
    title: str
    summary: str
    summary_version: int
    message_count: int
    active_message_count: int
    created_at: datetime
    updated_at: datetime


class ChatRequest(BaseModel):
    user_id: str = Field(min_length=1)
    conversation_id: str = Field(min_length=1)
    message: str = Field(min_length=1, max_length=20_000)
    enable_thinking: bool = False
    temperature: float = Field(default=0.7, ge=0, le=2)
    max_tokens: int = Field(default=512, ge=1, le=4096)


class CompactionInfo(BaseModel):
    performed: bool
    compacted_messages: int = 0
    summary_version: int = 0
    error: str | None = None


class RetrievedMemoryResponse(BaseModel):
    message_id: str
    conversation_id: str
    role: Literal["user", "assistant"]
    content: str
    score: float
    created_at: datetime


class VectorSearchInfo(BaseModel):
    performed: bool
    retrieved_count: int
    memories: list[RetrievedMemoryResponse]
    error: str | None = None


class ChatResponse(BaseModel):
    conversation_id: str
    message_id: str
    role: Literal["assistant"] = "assistant"
    content: str
    usage: dict[str, int | None]
    compaction: CompactionInfo
    vector_search: VectorSearchInfo


class VectorSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=20_000)
    limit: int = Field(default=5, ge=1, le=20)


class VectorSearchResponse(BaseModel):
    user_id: str
    query: str
    memories: list[RetrievedMemoryResponse]


class MessageResponse(BaseModel):
    message_id: str
    sequence: int
    role: Literal["user", "assistant"]
    content: str
    compacted: bool
    embedded: bool
    created_at: datetime


class MessageListResponse(BaseModel):
    conversation_id: str
    messages: list[MessageResponse]
