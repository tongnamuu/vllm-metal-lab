from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status

from gateway.config import Settings
from gateway.database import ConversationDatabase
from gateway.memory import ConversationBusyError, ConversationMemoryService
from gateway.models import (
    ChatRequest,
    ChatResponse,
    CompactionInfo,
    ConversationResponse,
    CreateConversationRequest,
    CreateUserRequest,
    MessageListResponse,
    MessageResponse,
    UserResponse,
)
from gateway.vllm_client import VLLMClient, VLLMError


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings.from_env()
    database = ConversationDatabase(settings.mongodb_uri, settings.mongodb_database)
    await database.start()
    vllm = VLLMClient(
        settings.vllm_base_url,
        settings.vllm_model,
        settings.vllm_timeout_seconds,
    )
    app.state.settings = settings
    app.state.database = database
    app.state.vllm = vllm
    app.state.memory = ConversationMemoryService(database, vllm, settings)
    try:
        yield
    finally:
        await vllm.close()
        await database.close()


app = FastAPI(
    title="vLLM MongoDB Conversation Gateway",
    version="1.0.0",
    description=(
        "MongoDB 8에 사용자별 전체 대화를 저장하고, 오래된 대화는 요약해 "
        "Qwen3.5 vLLM 서버에 전달하는 API입니다."
    ),
    lifespan=lifespan,
)


def get_database(request: Request) -> ConversationDatabase:
    return request.app.state.database


def get_memory(request: Request) -> ConversationMemoryService:
    return request.app.state.memory


def _conversation_response(document: dict[str, Any]) -> ConversationResponse:
    return ConversationResponse(
        conversation_id=document["_id"],
        user_id=document["user_id"],
        title=document["title"],
        summary=document.get("summary", ""),
        summary_version=document.get("summary_version", 0),
        message_count=document.get("message_count", 0),
        active_message_count=document.get("active_message_count", 0),
        created_at=document["created_at"],
        updated_at=document["updated_at"],
    )


@app.get("/")
async def root() -> dict[str, str]:
    return {
        "service": "vLLM MongoDB Conversation Gateway",
        "docs": "/docs",
        "health": "/health",
    }


@app.get("/health")
async def health(request: Request) -> dict[str, Any]:
    database: ConversationDatabase = request.app.state.database
    vllm: VLLMClient = request.app.state.vllm
    settings: Settings = request.app.state.settings
    vllm_healthy = await vllm.is_healthy()
    return {
        "status": "ok" if vllm_healthy else "degraded",
        "mongodb": {"status": "ok", "version": await database.server_version()},
        "vllm": {"status": "ok" if vllm_healthy else "unavailable"},
        "memory": {
            "compaction_trigger_messages": settings.compaction_trigger_messages,
            "compaction_batch_messages": settings.compaction_batch_messages,
            "compaction_keep_recent_messages": (
                settings.compaction_keep_recent_messages
            ),
            "context_max_messages": settings.context_max_messages,
        },
    }



@app.post(
    "/api/users", response_model=UserResponse, status_code=status.HTTP_201_CREATED
)
async def create_user(
    payload: CreateUserRequest,
    database: ConversationDatabase = Depends(get_database),
) -> UserResponse:
    document = await database.create_user(payload.display_name.strip())
    return UserResponse(
        user_id=document["_id"],
        display_name=document["display_name"],
        created_at=document["created_at"],
    )


@app.post(
    "/api/users/{user_id}/conversations",
    response_model=ConversationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_conversation(
    user_id: str,
    payload: CreateConversationRequest,
    database: ConversationDatabase = Depends(get_database),
) -> ConversationResponse:
    if await database.get_user(user_id) is None:
        raise HTTPException(status_code=404, detail="user not found")
    document = await database.create_conversation(user_id, payload.title.strip())
    return _conversation_response(document)


@app.get(
    "/api/users/{user_id}/conversations/{conversation_id}",
    response_model=ConversationResponse,
)
async def get_conversation(
    user_id: str,
    conversation_id: str,
    database: ConversationDatabase = Depends(get_database),
) -> ConversationResponse:
    document = await database.get_conversation(user_id, conversation_id)
    if document is None:
        raise HTTPException(status_code=404, detail="conversation not found")
    return _conversation_response(document)


@app.get(
    "/api/users/{user_id}/conversations/{conversation_id}/messages",
    response_model=MessageListResponse,
)
async def list_messages(
    user_id: str,
    conversation_id: str,
    include_compacted: bool = Query(default=True),
    database: ConversationDatabase = Depends(get_database),
) -> MessageListResponse:
    if await database.get_conversation(user_id, conversation_id) is None:
        raise HTTPException(status_code=404, detail="conversation not found")
    documents = await database.list_messages(conversation_id, include_compacted)
    return MessageListResponse(
        conversation_id=conversation_id,
        messages=[
            MessageResponse(
                message_id=document["_id"],
                sequence=document["sequence"],
                role=document["role"],
                content=document["content"],
                compacted=document.get("compacted_at") is not None,
                created_at=document["created_at"],
            )
            for document in documents
        ],
    )


@app.post("/api/chat", response_model=ChatResponse)
async def chat(
    payload: ChatRequest,
    memory: ConversationMemoryService = Depends(get_memory),
) -> ChatResponse:
    try:
        result = await memory.chat(
            user_id=payload.user_id,
            conversation_id=payload.conversation_id,
            content=payload.message.strip(),
            enable_thinking=payload.enable_thinking,
            temperature=payload.temperature,
            max_tokens=payload.max_tokens,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConversationBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except VLLMError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    compaction = result["compaction"]
    return ChatResponse(
        conversation_id=result["conversation_id"],
        message_id=result["message_id"],
        content=result["content"],
        usage=result["usage"],
        compaction=CompactionInfo(
            performed=compaction.performed,
            compacted_messages=compaction.compacted_messages,
            summary_version=compaction.summary_version,
            error=compaction.error,
        ),
    )
