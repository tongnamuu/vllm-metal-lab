from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from pymongo.errors import ConnectionFailure

from gateway.config import Settings
from gateway.main import health, lifespan


class GatewayLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_closes_database_when_startup_fails(self) -> None:
        database = AsyncMock()
        database.start.side_effect = ConnectionFailure("offline")
        with patch("gateway.main.ConversationDatabase", return_value=database):
            with self.assertRaises(ConnectionFailure):
                async with lifespan(FastAPI()):
                    self.fail("startup should not succeed")
        database.close.assert_awaited_once()

    async def test_health_is_degraded_when_index_is_not_queryable(self) -> None:
        database = AsyncMock()
        database.server_version.return_value = "8.3.4"
        database.vector_index_status.return_value = "NOT_QUERYABLE"
        vllm = AsyncMock()
        vllm.is_healthy.return_value = True
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
            database=database, vllm=vllm, settings=Settings.from_env(),
            embedding_backfilled=0,
        )))
        result = await health(request)
        self.assertEqual(result["status"], "degraded")
        self.assertEqual(result["vector_search"]["status"], "not_queryable")
        database.server_version.side_effect = ConnectionFailure("offline")
        result = await health(request)
        self.assertEqual(result["status"], "degraded")
        self.assertEqual(result["mongodb"]["status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
