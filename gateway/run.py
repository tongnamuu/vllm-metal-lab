"""Launch the local gateway; shell variables take precedence over .env."""
from __future__ import annotations

import os
from pathlib import Path

import uvicorn
from dotenv import load_dotenv


def main() -> None:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    uvicorn.run(
        "gateway.main:app",
        host=os.getenv("GATEWAY_HOST", "127.0.0.1"),
        port=int(os.getenv("GATEWAY_PORT", "8080")),
    )


if __name__ == "__main__":
    main()
