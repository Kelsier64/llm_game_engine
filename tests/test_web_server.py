"""Web server + session tests, driven with a stubbed engine (no API key).

Two flavors:
- Full HTTP/WebSocket integration via Starlette's TestClient for the happy
  path (connect handshake, per-turn message ordering, no leak of
  result.problems).
- Direct WebSession/_dispatch unit tests for the branches that are awkward to
  race over a synchronous socket (busy, session-over, debug gating, death).

The engine factory is injected into SessionManager, so every session runs the
deterministic proposer/suggester stubs from tests/test_pipeline.py.
"""

import asyncio

from fastapi.testclient import TestClient
from pydantic_ai import Agent
from pydantic_ai.models.test import TestModel

from engine.agents.suggest import ActionSuggester
from engine.api import GameEngine
from engine.core import Entity, Event, Speak, WorldState
from engine.io.web.server import _dispatch, create_app
from engine.io.web.sessions import SessionManager
from engine.llm.schemas import ActionSuggestions

from .test_pipeline import PICKUP, make_agents, proposer_stub

_SPEAK = {
    "effects": [{"type": "speak", "entity_id": "hero", "utterance": "Hello."}],
    "summary_note": "The hero speaks.",
    "duration_minutes": 1,
}

_CROSS = {
    "effects": [
        {"type": "move_to", "entity_id": "hero", "location_id": "castle", "tile": [5, 5]}
    ],
    "summary_note": "The hero crosses into the castle.",
    "duration_minutes": 10,
}


def _stub_manager(world, options, *, proposals=(PICKUP,), debug=False) -> SessionManager:
    def factory(scenario_path, save_path):
        engine = GameEngine(
            world, make_agents(proposer_stub(*proposals)), player_id="hero"
        )
        engine.attach_suggester(
            ActionSuggester(
                Agent(
                    TestModel(custom_output_args={"options": list(options)}),
                    output_type=ActionSuggestions,
                )
            )
        )
        return engine, "hero"

    return SessionManager(factory, debug=debug)


def _hp_world(space, start_time) -> WorldState:
    hero = Entity(
        id="hero",
        kind="character",
        name="Hero",
        location_id="forest",
        tile=(1, 1),
        props={"hp": 5.0, "hp_max": 5.0},
    )
    return WorldState.genesis(space, [hero], start_time)


# --------------------------------------------------------- HTTP/WS integration


def test_create_session_and_connect_handshake(world: WorldState):
    client = TestClient(create_app(_stub_manager(world, ["look around"])))

    resp = client.post("/api/sessions", json={"scenario": "tavern"})
    assert resp.status_code == 200
    sid = resp.json()["session_id"]

    with client.websocket_connect(f"/ws/{sid}") as ws:
        info = ws.receive_json()
        assert info["type"] == "session_info"
        assert info["player_id"] == "hero" and info["debug"] is False
        # A snapshot and a suggestions menu arrive to prime the client.
        types = []
        while "suggestions" not in types:
            types.append(ws.receive_json()["type"])
        assert "snapshot" in types


def test_unknown_scenario_is_404(world: WorldState):
    client = TestClient(create_app(_stub_manager(world, [])))
    resp = client.post("/api/sessions", json={"scenario": "does_not_exist"})
    assert resp.status_code == 404


def test_intent_turn_message_order_and_no_problem_leak(world: WorldState):
    client = TestClient(create_app(_stub_manager(world, ["look around"])))
    sid = client.post("/api/sessions", json={"scenario": "tavern"}).json()["session_id"]

    with client.websocket_connect(f"/ws/{sid}") as ws:
        # Drain the connect handshake up to the first suggestions menu.
        while ws.receive_json()["type"] != "suggestions":
            pass

        ws.send_json({"type": "intent", "text": "pick up the sword"})
        frames = []
        while True:
            frame = ws.receive_json()
            frames.append(frame)
            if frame["type"] == "turn_ended":
                break

        seq = [f["type"] for f in frames]
        assert seq[0] == "turn_started"
        # Committed events stream before the narration text.
        assert "event" in seq
        assert seq.index("event") < seq.index("narration")
        # The canonical tail order.
        for kind in ("narration", "perception", "snapshot", "turn_ended"):
            assert kind in seq
        assert seq.index("narration") < seq.index("perception") < seq.index(
            "snapshot"
        ) < seq.index("turn_ended")

        narration = next(f for f in frames if f["type"] == "narration")
        assert narration["text"] == "敘事。" and narration["ok"] is True
        # result.problems must never reach any frame.
        assert all("problems" not in f for f in frames)

        # Suggestions arrive after the turn ends (outside the hot path).
        assert ws.receive_json()["type"] == "suggestions"


def test_rejected_intent_shows_narration_without_problems(world: WorldState):
    # PICKUP twice: the second re-delivery of the held sword is rejected by the
    # Transfer guard — an ok=False narration, and still no problems leak.
    client = TestClient(create_app(_stub_manager(world, ["look around"])))
    sid = client.post("/api/sessions", json={"scenario": "tavern"}).json()["session_id"]

    with client.websocket_connect(f"/ws/{sid}") as ws:
        while ws.receive_json()["type"] != "suggestions":
            pass
        ws.send_json({"type": "intent", "text": "pick up the sword"})
        while ws.receive_json()["type"] != "turn_ended":
            pass
        while ws.receive_json()["type"] != "suggestions":
            pass

        ws.send_json({"type": "intent", "text": "pick up the sword again"})
        frames = []
        while True:
            frame = ws.receive_json()
            frames.append(frame)
            if frame["type"] == "turn_ended":
                break
        narration = next(f for f in frames if f["type"] == "narration")
        assert narration["ok"] is False
        assert all("problems" not in f for f in frames)


def test_look_message_resends_snapshot(world: WorldState):
    client = TestClient(create_app(_stub_manager(world, [])))
    sid = client.post("/api/sessions", json={"scenario": "tavern"}).json()["session_id"]
    with client.websocket_connect(f"/ws/{sid}") as ws:
        while ws.receive_json()["type"] != "suggestions":
            pass
        ws.send_json({"type": "look"})
        assert ws.receive_json()["type"] == "snapshot"


# ------------------------------------------------------- direct branch tests


async def _started(manager: SessionManager) -> tuple:
    session = manager.create_session("scenarios/tavern.yaml", "tavern", None)
    await session.ensure_started()
    queue: asyncio.Queue[str] = asyncio.Queue()
    session.clients.append(queue)
    return session, queue


def _drain(queue: asyncio.Queue) -> list[str]:
    out = []
    while not queue.empty():
        out.append(queue.get_nowait())
    return out


async def test_intent_while_locked_returns_busy(world: WorldState):
    session, queue = await _started(_stub_manager(world, []))
    await session.lock.acquire()
    try:
        await _dispatch(session, queue, '{"type":"intent","text":"x"}', set())
    finally:
        session.lock.release()
    sent = _drain(queue)
    assert any('"type":"error"' in m and '"code":"busy"' in m for m in sent)


async def test_intent_after_game_over_is_rejected(world: WorldState):
    session, queue = await _started(_stub_manager(world, []))
    session.over = True
    await _dispatch(session, queue, '{"type":"intent","text":"x"}', set())
    sent = _drain(queue)
    assert any('"code":"session_over"' in m for m in sent)


async def test_debug_set_prop_forbidden_without_debug(world: WorldState):
    session, queue = await _started(_stub_manager(world, [], debug=False))
    msg = '{"type":"debug_set_prop","entity_id":"hero","key":"mood","value":"grim"}'
    await _dispatch(session, queue, msg, set())
    assert any('"code":"forbidden"' in m for m in _drain(queue))
    assert "mood" not in session.engine.world.get("hero").props


async def test_debug_set_prop_applies_with_debug(world: WorldState):
    session, queue = await _started(_stub_manager(world, [], debug=True))
    msg = '{"type":"debug_set_prop","entity_id":"hero","key":"mood","value":"grim"}'
    await _dispatch(session, queue, msg, set())
    assert session.engine.world.get("hero").props["mood"] == "grim"
    assert any('"type":"snapshot"' in m for m in _drain(queue))


async def test_bad_message_reports_error(world: WorldState):
    session, queue = await _started(_stub_manager(world, []))
    await _dispatch(session, queue, '{"type":"nonsense"}', set())
    assert any('"code":"bad_message"' in m for m in _drain(queue))


async def test_cross_location_move_emits_midturn_snapshot(world: WorldState):
    # When the player changes location during a turn, on_event pushes a fresh
    # snapshot immediately (so the client can rebuild the new room mid-turn),
    # in addition to the end-of-turn snapshot.
    session, queue = await _started(_stub_manager(world, [], proposals=(_CROSS,)))
    await session.run_turn("go to the castle")
    frames = _drain(queue)
    snapshots = [m for m in frames if '"type":"snapshot"' in m]
    assert len(snapshots) >= 2
    assert session.engine.world.get("hero").location_id == "castle"


async def test_on_event_swallows_subscriber_errors(world: WorldState):
    # A raise inside on_event would abort the engine's publish loop (invariant
    # #6). Force snapshot_message to fail by unplacing the player, then publish.
    session, queue = await _started(_stub_manager(world, []))
    hero = session.engine.world.get("hero")
    hero.location_id = None
    hero.tile = None
    session.last_location = "forest"  # force the location-change → snapshot branch
    ev = Event(
        seq=999,
        game_time=session.engine.world.clock.now,
        actor_id="hero",
        effects=[Speak(entity_id="hero", utterance="still here")],
        location_id=None,
    )
    session.on_event(ev)  # must not raise despite project_scene() failing


async def test_player_death_ends_turn_and_blocks_further_intents(space, start_time):
    manager = _stub_manager(_hp_world(space, start_time), [], proposals=(_SPEAK,))
    session, queue = await _started(manager)
    # A mortal wound lands (as an NPC blow would during catch-up).
    session.engine.modify_num("hero", "hp", -100, minimum=0)
    _drain(queue)  # discard the streamed wound/death events

    await session.run_turn("look around")
    assert session.over is True
    assert any('"type":"game_over"' in m for m in _drain(queue))

    await _dispatch(session, queue, '{"type":"intent","text":"again"}', set())
    assert any('"code":"session_over"' in m for m in _drain(queue))
