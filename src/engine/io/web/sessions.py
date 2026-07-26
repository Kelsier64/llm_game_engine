"""Per-connection game sessions and their manager.

Mirrors the Discord bot's `GameSession` pattern (one engine per game, an
`asyncio.Lock` serializing turns) and adds what a browser needs: a fan-out of
the engine's event stream to every connected socket, and a scrollback history
for reconnects.

The one engine subscriber registered per session (`on_event`) is the
progressive-streaming tap: `submit_intent` and `catch_up_npcs` publish
committed events one at a time, and each visible one is pushed to every
client's queue as it happens — so the browser can animate an NPC walking or
speaking *before* the turn's narration text arrives, filling the LLM latency.

`SessionManager` takes an injectable `engine_factory` (default: the CLI's
`build_engine`) so tests drive real sessions with a stubbed engine — no API
key, exactly like `tests/test_discord_bot.py`.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from engine.api import GameEngine
from engine.core.events import Event
from engine.io.cli import build_engine
from engine.io.web.projection import project_event, project_scene
from engine.io.web.protocol import (
    EventMsg,
    GameOverMsg,
    NarrationMsg,
    PerceptionMsg,
    ServerMessage,
    SessionInfoMsg,
    SnapshotMsg,
    SuggestionsMsg,
    TurnEndedMsg,
    TurnStartedMsg,
    server_to_json,
)

EngineFactory = Callable[[str, str | None], tuple[GameEngine, str]]

_HISTORY_LIMIT = 200  # scrollback lines replayed to a reconnecting client


@dataclass
class WebSession:
    session_id: str
    engine: GameEngine
    player_id: str
    scenario: str
    debug: bool = False
    save_path: str | None = None

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    hints: bool = True
    over: bool = False
    started: bool = False

    # One queue per connected socket; the WS sender task drains it. Messages
    # are pre-serialized JSON strings so history entries and live pushes are
    # the same shape.
    clients: list[asyncio.Queue[str]] = field(default_factory=list)
    history: deque[str] = field(default_factory=lambda: deque(maxlen=_HISTORY_LIMIT))
    suggestions: list[str] = field(default_factory=list)
    last_location: str | None = None

    # ------------------------------------------------------------- event tap

    def on_event(self, event: Event) -> None:
        """Engine subscriber: stream each visible committed event to clients.

        Silent until the session has booted (the opening `catch_up_npcs` runs
        before any turn and its results belong to the initial snapshot, not to
        animation) and after it ends. When the player's own action moves them
        to a new location, a fresh snapshot is pushed immediately so the client
        has the new room's geometry mid-turn, before `turn_ended`.
        """
        if self.over or not self.started:
            return
        # A subscriber must never break the engine's publish loop (invariant #6):
        # _publish calls us with no try/except, so a raise here would abort the
        # turn mid-publish and desync every client. Swallow anything.
        try:
            projected = project_event(self.engine.world, self.player_id, event)
            if projected is not None:
                self.broadcast(EventMsg(event=projected))
            player = self.engine.world.entities.get(self.player_id)
            if player is not None and player.location_id != self.last_location:
                self.last_location = player.location_id
                self.broadcast(self.snapshot_message())
        except Exception:
            pass

    # ------------------------------------------------------------- delivery

    def broadcast(self, message: ServerMessage) -> None:
        text = server_to_json(message)
        for queue in self.clients:
            queue.put_nowait(text)

    def log(self, message: ServerMessage) -> None:
        """Broadcast a scrollback message and remember it for reconnects."""
        text = server_to_json(message)
        self.history.append(text)
        for queue in self.clients:
            queue.put_nowait(text)

    def send_to(self, queue: asyncio.Queue[str], message: ServerMessage) -> None:
        queue.put_nowait(server_to_json(message))

    def snapshot_message(self) -> SnapshotMsg:
        scene = project_scene(self.engine.world, self.player_id)
        scene.over = self.over
        return SnapshotMsg(scene=scene)

    # --------------------------------------------------------------- lifecycle

    async def ensure_started(self) -> None:
        """Run the opening catch-up exactly once, under the turn lock."""
        async with self.lock:
            if self.started:
                return
            await self.engine.catch_up_npcs()
            lines = list(self.engine.perception.drain(self.player_id))
            if lines:
                self.history.append(server_to_json(PerceptionMsg(lines=lines)))
            self.suggestions = (
                await self.engine.suggest_actions(self.player_id)
                if self.hints
                else []
            )
            self.last_location = self.engine.world.get(self.player_id).location_id
            self.started = True

    async def connect(self, queue: asyncio.Queue[str]) -> None:
        """Register a socket's queue and prime it with the current state.

        Order: session_info → current snapshot → scrollback → suggestions
        (→ game_over if already ended). The fresh snapshot is authoritative, so
        a reconnecting client always resyncs regardless of what it missed.

        game_over is connection state, not scrollback: `run_turn` only
        broadcasts it, and this tail is the one durable copy. Logging it too
        would replay it a second time here and double the banner.
        """
        self.clients.append(queue)
        self.send_to(
            queue,
            SessionInfoMsg(
                session_id=self.session_id,
                scenario=self.scenario,
                player_id=self.player_id,
                debug=self.debug,
            ),
        )
        await self.ensure_started()
        self.send_to(queue, self.snapshot_message())
        for text in self.history:
            queue.put_nowait(text)
        self.send_to(queue, SuggestionsMsg(options=self.suggestions))
        if self.over:
            self.send_to(queue, GameOverMsg(text=_GAME_OVER_TEXT))

    def disconnect(self, queue: asyncio.Queue[str]) -> None:
        if queue in self.clients:
            self.clients.remove(queue)

    # -------------------------------------------------------------------- turn

    async def run_turn(self, intent: str) -> None:
        """One player action, mirroring discord_bot.run_intent's structure.

        Events stream out via `on_event` during the awaits; this method adds
        the turn framing (turn_started/narration/perception/snapshot/
        turn_ended) and, off the hot path, the refreshed suggestions.
        """
        intent = intent.strip()
        if not intent or self.over:
            return
        async with self.lock:
            self.broadcast(TurnStartedMsg(intent=intent))
            try:
                result = await self.engine.submit_intent(self.player_id, intent)
                # Only the in-world narration reaches the player; result.problems
                # are model-facing correction jargon and stay hidden, same as CLI.
                self.log(NarrationMsg(text=result.narration, ok=result.ok))
                await self.engine.catch_up_npcs()
                lines = list(self.engine.perception.drain(self.player_id))
                # Always send a perception frame (uniform per-turn shape), but
                # only remember non-empty ones for reconnect scrollback.
                if lines:
                    self.log(PerceptionMsg(lines=lines))
                else:
                    self.broadcast(PerceptionMsg(lines=lines))
                if self.engine.world.get(self.player_id).props.get("dead"):
                    self.over = True
                    # Broadcast, don't log: `connect()` re-sends it to every
                    # reconnecting client, so a history copy would duplicate it.
                    self.broadcast(GameOverMsg(text=_GAME_OVER_TEXT))
            finally:
                # Whatever happened, close the turn so the client re-enables
                # input and resyncs — an unexpected engine raise must not leave
                # the browser stuck on a spinner.
                self.broadcast(self.snapshot_message())
                self.broadcast(TurnEndedMsg())
        # Suggestions run outside the lock so the several-second suggester call
        # never blocks the player's next input; a late menu just repopulates.
        if not self.over:
            await self.refresh_suggestions()

    async def refresh_suggestions(self) -> None:
        """Rebuild and broadcast the action menu (empty when hints are off).

        Awaits a several-second small-model call, so every caller runs it off
        the socket's receive loop. `hints` is re-read *after* the await: a
        player who toggled hints off mid-call must not get the in-flight menu
        landing on top of the empty one.
        """
        options = await self.engine.suggest_actions(self.player_id) if self.hints else []
        if not self.hints:
            options = []
        self.suggestions = options
        self.broadcast(SuggestionsMsg(options=options))


_GAME_OVER_TEXT = "You have fallen. This is where the journey ends."


class SessionManager:
    """Owns the live sessions and the engine factory that builds them."""

    def __init__(
        self,
        engine_factory: EngineFactory = build_engine,
        *,
        debug: bool = False,
    ) -> None:
        self.engine_factory = engine_factory
        self.debug = debug
        self.sessions: dict[str, WebSession] = {}

    def create_session(
        self, scenario_path: str, scenario_name: str, save_path: str | None = None
    ) -> WebSession:
        engine, player_id = self.engine_factory(scenario_path, save_path)
        session = WebSession(
            session_id=uuid.uuid4().hex[:12],
            engine=engine,
            player_id=player_id,
            scenario=scenario_name,
            debug=self.debug,
            save_path=save_path,
        )
        # The lone subscriber for this session's lifetime. subscribe() has no
        # unsubscribe; on_event guards on `over`, and the engine is discarded
        # with the session, so a dead callback is harmless.
        engine.subscribe(session.on_event)
        self.sessions[session.session_id] = session
        return session

    def get(self, session_id: str) -> WebSession | None:
        return self.sessions.get(session_id)
