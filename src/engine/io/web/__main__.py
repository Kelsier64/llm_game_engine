"""Run the web frontend server.

    uv run --extra web python -m engine.io.web [--host 127.0.0.1] [--port 8000] [--debug]

Needs Azure creds in .env (same as the CLI) for the live model. `--debug`
enables the `debug_set_prop` message (the browser's equivalent of `/set`).
"""

from __future__ import annotations

import argparse

import uvicorn
from dotenv import load_dotenv

from engine.io.web.server import create_app
from engine.io.web.sessions import SessionManager


def main() -> None:
    parser = argparse.ArgumentParser(description="LLM game engine — web frontend")
    # 127.0.0.1, not localhost: the Vite dev proxy targets 127.0.0.1, and the
    # two don't always resolve to the same interface on Windows.
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "--debug",
        action="store_true",
        help="enable the debug_set_prop message (browser /set equivalent)",
    )
    args = parser.parse_args()

    load_dotenv()
    app = create_app(SessionManager(debug=args.debug))
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
