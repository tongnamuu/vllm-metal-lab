from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Literal

import torch
import torch.nn.functional as functional
from transformers import AutoModel, AutoTokenizer


class EmbeddingError(RuntimeError):
    pass


class LocalEmbeddingService:
    def __init__(
        self,
        model_name: str,
        dimensions: int,
        max_length: int,
        cache_dir: str | None = None,
    ) -> None:
        self.model_name = model_name
        self.dimensions = dimensions
        self.max_length = max_length
        self.cache_dir = str(Path(cache_dir).expanduser()) if cache_dir else None
        self.tokenizer = None
        self.model = None
        self._encode_lock = asyncio.Lock()

    async def start(self) -> None:
        await asyncio.to_thread(self._load)

    def _load(self) -> None:
        try:
            self.tokenizer = AutoTokenizer.from_pretrained(
                self.model_name, cache_dir=self.cache_dir
            )
            self.model = AutoModel.from_pretrained(
                self.model_name, cache_dir=self.cache_dir
            )
            self.model.eval()
            model_dimensions = int(self.model.config.hidden_size)
        except Exception as exc:
            raise EmbeddingError(
                f"failed to load embedding model {self.model_name}"
            ) from exc
        if model_dimensions != self.dimensions:
            raise EmbeddingError(
                f"embedding dimension mismatch: configured={self.dimensions}, "
                f"model={model_dimensions}"
            )

    async def encode_query(self, text: str) -> list[float]:
        return (await self._encode([text], "query"))[0]

    async def encode_passages(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return await self._encode(texts, "passage")

    async def _encode(
        self, texts: list[str], kind: Literal["query", "passage"]
    ) -> list[list[float]]:
        # The shared tokenizer mutates padding/truncation state during a call.
        async with self._encode_lock:
            return await asyncio.to_thread(self._encode_sync, texts, kind)

    def _encode_sync(
        self, texts: list[str], kind: Literal["query", "passage"]
    ) -> list[list[float]]:
        if self.tokenizer is None or self.model is None:
            raise EmbeddingError("embedding model is not loaded")
        prefixed = [f"{kind}: {text}" for text in texts]
        try:
            batch = self.tokenizer(
                prefixed,
                max_length=self.max_length,
                padding=True,
                truncation=True,
                return_tensors="pt",
            )
            with torch.inference_mode():
                output = self.model(**batch)
            attention_mask = batch["attention_mask"]
            token_embeddings = output.last_hidden_state.masked_fill(
                ~attention_mask[..., None].bool(), 0.0
            )
            embeddings = token_embeddings.sum(dim=1) / attention_mask.sum(
                dim=1
            )[..., None]
            normalized = functional.normalize(embeddings, p=2, dim=1)
            return normalized.cpu().tolist()
        except Exception as exc:
            raise EmbeddingError("failed to generate embeddings") from exc
