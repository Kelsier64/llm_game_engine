"""Web frontend: a 2D browser renderer over the same GameEngine.

The engine stays headless and art-agnostic. This package adds a FastAPI
server (`server.py`) that manages one game session per connection
(`sessions.py`), a structured scene projection with the same visibility rules
as the text view (`projection.py`), and a versioned wire protocol
(`protocol.py`). Every input path lands on `GameEngine.submit_intent`, so no
authority leaks in — the browser is just another frontend.

Run: uv run --extra web python -m engine.io.web   (needs Azure creds in .env)
"""
