from __future__ import annotations

from typing import Any

import httpx


class VLLMError(RuntimeError):
    pass


class VLLMClient:
    def __init__(self, base_url: str, model: str, timeout_seconds: int) -> None:
        self.base_url = base_url
        self.model = model
        self.client = httpx.AsyncClient(timeout=timeout_seconds)

    async def close(self) -> None:
        await self.client.aclose()

    async def is_healthy(self) -> bool:
        try:
            response = await self.client.get(f"{self.base_url}/models", timeout=3)
            return response.is_success
        except httpx.HTTPError:
            return False

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        enable_thinking: bool,
        temperature: float,
        max_tokens: int,
    ) -> tuple[str, dict[str, int | None]]:
        payload = {
            "model": self.model,
            "messages": messages,
            "chat_template_kwargs": {"enable_thinking": enable_thinking},
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        try:
            response = await self.client.post(
                f"{self.base_url}/chat/completions", json=payload
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            detail = ""
            if isinstance(exc, httpx.HTTPStatusError):
                detail = f": {exc.response.text[:500]}"
            raise VLLMError(f"vLLM request failed{detail}") from exc

        data: dict[str, Any] = response.json()
        message = data["choices"][0]["message"]
        content = message.get("content")
        if not content:
            raise VLLMError(
                "vLLM returned no final content; increase max_tokens or disable thinking"
            )
        usage = data.get("usage") or {}
        return str(content), {
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "total_tokens": usage.get("total_tokens"),
        }
