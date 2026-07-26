"""FastAPI app: REST for lobby actions, one WebSocket per game connection.

Gameplay is all on the socket; REST is only the lobby (list scenarios/saves,
create a session). The built Vite bundle is served from `web/dist` when it
exists; otherwise `/` shows a short how-to-build placeholder so the server is
useful before the frontend is built.

`create_app(manager)` takes an injectable `SessionManager`, so tests mount the
app with a stub engine factory and drive it via Starlette's TestClient — no
running server, no API key.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

import yaml
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from engine.core.world import ApplyError
from engine.io.persistence import SaveFile, ScenarioMismatch
from engine.io.web.protocol import (
    CreateSessionRequest,
    CreateSessionResponse,
    DebugSetPropMsg,
    ErrorMsg,
    IntentMsg,
    LookMsg,
    SaveInfo,
    ScenarioInfo,
    SetHintsMsg,
    client_from_json,
)
from engine.io.web.sessions import SessionManager, WebSession

SCENARIOS_DIR = Path("scenarios")
SAVES_DIR = Path("saves")
WEB_DIST = Path("web") / "dist"

_PLACEHOLDER_HTML = """<!doctype html>
<meta charset="utf-8"><title>LLM game engine — web frontend</title>
<body style="font-family:system-ui;max-width:40rem;margin:4rem auto;line-height:1.6">
<h1>Backend is running.</h1>
<p>The browser client hasn't been built yet. Build it with
<code>cd web &amp;&amp; npm install &amp;&amp; npm run build</code>, then reload — or run the Vite
dev server (<code>npm run dev</code>) which proxies the API and WebSocket here.</p>
<p>REST is live now: <code>GET /api/scenarios</code>, <code>GET /api/saves</code>,
<code>POST /api/sessions</code>; play over <code>WS /ws/{session_id}</code>.</p>
</body>"""


def _scenario_name(path: Path) -> str:
    """The scenario's declared name, falling back to the file stem."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        name = data.get("name")
        return name if isinstance(name, str) and name else path.stem
    except Exception:
        return path.stem


def _safe_slot(slot: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", slot)


def _save_path(slot: str) -> Path:
    return SAVES_DIR / f"web_{_safe_slot(slot)}.db"


def create_app(manager: SessionManager | None = None) -> FastAPI:
    manager = manager or SessionManager()
    app = FastAPI(title="LLM game engine — web")

    @app.get("/api/scenarios")
    def list_scenarios() -> list[ScenarioInfo]:
        return [
            ScenarioInfo(id=p.stem, name=_scenario_name(p))
            for p in sorted(SCENARIOS_DIR.glob("*.yaml"))
        ]

    @app.get("/api/saves")
    def list_saves() -> list[SaveInfo]:
        infos: list[SaveInfo] = []
        for p in sorted(SAVES_DIR.glob("web_*.db")):
            slot = p.stem[len("web_"):]
            try:
                save = SaveFile(p)
                count = save.count()
                scenario = save.meta("scenario")
                save.close()
            except Exception:
                continue
            # Pre-`bind_scenario` saves record nothing. The slot doubled as the
            # scenario id for saves this lobby created, so try that — and if no
            # such scenario exists, report "" and let the client grey the row
            # out rather than offering a Continue that can only 404.
            if scenario is None:
                scenario = slot if (SCENARIOS_DIR / f"{slot}.yaml").exists() else ""
            infos.append(SaveInfo(slot=slot, scenario=scenario, events=count))
        return infos

    @app.post("/api/sessions")
    def create_session(body: CreateSessionRequest) -> CreateSessionResponse:
        path = SCENARIOS_DIR / f"{body.scenario}.yaml"
        if not path.exists():
            raise HTTPException(status_code=404, detail=f"no scenario {body.scenario!r}")
        save_path = str(_save_path(body.save)) if body.save else None
        try:
            session = manager.create_session(str(path), body.scenario, save_path)
        except ScenarioMismatch as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return CreateSessionResponse(session_id=session.session_id)

    @app.websocket("/ws/{session_id}")
    async def game_socket(websocket: WebSocket, session_id: str) -> None:
        session = manager.get(session_id)
        if session is None:
            # Accept *then* close: closing before accept is an ASGI handshake
            # denial (HTTP 403), and a rejected handshake never hands the
            # browser a close code — it sees 1006 and reconnects forever on a
            # stale deep link. Accepting first makes 4404 actually arrive, so
            # the client can drop the link and go back to the menu.
            await websocket.accept()
            await websocket.close(code=4404)
            return
        await websocket.accept()
        queue: asyncio.Queue[str] = asyncio.Queue()
        # Start the sender before connect() so session_info flushes immediately,
        # rather than waiting behind the (possibly slow) opening catch-up.
        sender = asyncio.create_task(_pump(websocket, queue))
        await session.connect(queue)
        turns: set[asyncio.Task] = set()
        try:
            while True:
                raw = await websocket.receive_text()
                await _dispatch(session, queue, raw, turns)
        except WebSocketDisconnect:
            pass
        finally:
            session.disconnect(queue)
            sender.cancel()
            for task in turns:
                task.cancel()

    if WEB_DIST.is_dir():
        app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="static")
    else:

        @app.get("/")
        def placeholder() -> HTMLResponse:
            return HTMLResponse(_PLACEHOLDER_HTML)

    return app


async def _pump(websocket: WebSocket, queue: "asyncio.Queue[str]") -> None:
    """Sole writer to the socket: drain the client's queue to the wire.

    If a send fails (client vanished before the receiver noticed), tear the
    socket down promptly so on_event stops enqueuing into a dead pipe.
    """
    try:
        while True:
            text = await queue.get()
            await websocket.send_text(text)
    except asyncio.CancelledError:
        raise
    except Exception:
        try:
            await websocket.close()
        except Exception:
            pass


async def _dispatch(
    session: WebSession,
    queue: "asyncio.Queue[str]",
    raw: str,
    turns: "set[asyncio.Task]",
) -> None:
    try:
        message = client_from_json(raw)
    except ValidationError:
        session.send_to(queue, ErrorMsg(code="bad_message", message="unparseable message"))
        return

    match message:
        case IntentMsg():
            if session.over:
                session.send_to(queue, ErrorMsg(code="session_over"))
                return
            if session.lock.locked():
                session.send_to(queue, ErrorMsg(code="busy", message="a turn is resolving"))
                return
            # Run as a background task so the receiver keeps reading — a second
            # intent arriving mid-turn then finds the lock held and gets `busy`.
            task = asyncio.create_task(session.run_turn(message.text))
            turns.add(task)
            task.add_done_callback(turns.discard)
        case LookMsg():
            session.send_to(queue, session.snapshot_message())
        case SetHintsMsg():
            session.hints = message.on
            # Background task, like an intent: awaiting the suggester here
            # would stall this socket's receive loop for the several seconds
            # the small model takes — the player couldn't even type in the
            # meantime, and `busy` replies would stop arriving.
            task = asyncio.create_task(session.refresh_suggestions())
            turns.add(task)
            task.add_done_callback(turns.discard)
        case DebugSetPropMsg():
            if not session.debug:
                session.send_to(queue, ErrorMsg(code="forbidden", message="debug mode is off"))
                return
            if session.lock.locked():
                session.send_to(queue, ErrorMsg(code="busy", message="a turn is resolving"))
                return
            try:
                session.engine.set_prop(message.entity_id, message.key, message.value)
            except (KeyError, ApplyError) as exc:
                session.send_to(queue, ErrorMsg(code="bad_message", message=str(exc)))
                return
            session.broadcast(session.snapshot_message())
