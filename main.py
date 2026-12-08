#!/usr/bin/env python3
"""Serve 数据探查 on a fixed local port.

    python main.py

Then open http://127.0.0.1:47241
"""

import uvicorn

from app.config import HOST, PORT
from app.server import app


def main() -> None:
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")


if __name__ == "__main__":
    main()
