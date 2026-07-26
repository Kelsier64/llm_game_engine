"""The web wire contract: every message the browser and server exchange.

Two discriminated unions — `ServerMessage` and `ClientMessage` — plus the
structured scene models the renderer draws from. Everything is pydantic, so
the same `TypeAdapter` that validates a message also serializes it, and the
tests can round-trip both directions without a running server.

The scene models here are the *shape* of what the player may see; the rules
for *what fills them* live in `projection.py`, the structured twin of
`resolve/view.py`. Optional fields (`sprite`, `theme`) are Phase-D visual
hints — absent in every current scenario and safely defaulted, so the
protocol is forward-compatible from day one.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field, TypeAdapter

from engine.core.entity import PropValue, Tile
from engine.core.events import Event

# --------------------------------------------------------------- scene models


class LandmarkView(BaseModel):
    name: str
    description: str = ""
    anchor: Tile
    sprite: str | None = None  # Phase-D scenario hint; None → frontend resolves


class ExitView(BaseModel):
    name: str
    to_location: str
    to_name: str  # resolved target name, so the client needn't hold the graph
    position: Tile
    arrival: Tile


class LocationView(BaseModel):
    id: str
    name: str
    description: str = ""
    width: int
    height: int
    blocked: list[Tile]
    theme: str | None = None  # Phase-D scenario hint; None → default theme


class EntityView(BaseModel):
    """A non-player entity as the player may see it.

    `props` is a visibility-filtered whitelist (never the full prop dict), and
    `contents` is populated only for open, non-character containers — mirroring
    the text view. `None` contents means "opaque" (a character's pockets, a
    locked container); an empty list means "open and empty".
    """

    id: str
    kind: str
    name: str
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    tile: Tile | None = None
    props: dict[str, PropValue] = Field(default_factory=dict)
    prop_meta: dict[str, str] = Field(default_factory=dict)
    contents: list["EntityView"] | None = None


class PlayerView(BaseModel):
    """The player's own token — full props (including hp/hp_max for the HP bar)."""

    id: str
    name: str
    description: str = ""
    tile: Tile | None = None
    props: dict[str, PropValue] = Field(default_factory=dict)
    prop_meta: dict[str, str] = Field(default_factory=dict)


class SceneSnapshot(BaseModel):
    game_time: datetime
    location: LocationView
    landmarks: list[LandmarkView] = Field(default_factory=list)
    exits: list[ExitView] = Field(default_factory=list)
    entities: list[EntityView] = Field(default_factory=list)  # others at this location
    inventory: list[EntityView] = Field(default_factory=list)  # player's own items
    player: PlayerView
    over: bool = False


# ------------------------------------------------------------- server → client


class SessionInfoMsg(BaseModel):
    type: Literal["session_info"] = "session_info"
    session_id: str
    scenario: str
    player_id: str
    debug: bool = False


class SnapshotMsg(BaseModel):
    type: Literal["snapshot"] = "snapshot"
    scene: SceneSnapshot


class TurnStartedMsg(BaseModel):
    type: Literal["turn_started"] = "turn_started"
    intent: str


class EventMsg(BaseModel):
    """A single committed, visibility-filtered engine event — drives animation.

    Carries the engine's own `Event` verbatim (tile-by-tile move trails,
    speak utterances, transfers), so the client animates from the same canon
    the engine committed.
    """

    type: Literal["event"] = "event"
    event: Event


class NarrationMsg(BaseModel):
    type: Literal["narration"] = "narration"
    text: str
    ok: bool = True  # ResolveResult.ok; a rejection is ok=False, still in-world


class PerceptionMsg(BaseModel):
    type: Literal["perception"] = "perception"
    lines: list[str] = Field(default_factory=list)


class SuggestionsMsg(BaseModel):
    type: Literal["suggestions"] = "suggestions"
    options: list[str] = Field(default_factory=list)


class GameOverMsg(BaseModel):
    type: Literal["game_over"] = "game_over"
    text: str


class TurnEndedMsg(BaseModel):
    type: Literal["turn_ended"] = "turn_ended"


class ErrorMsg(BaseModel):
    type: Literal["error"] = "error"
    code: str  # "busy" | "bad_message" | "session_over" | "forbidden"
    message: str = ""


ServerMessage = Annotated[
    Union[
        SessionInfoMsg,
        SnapshotMsg,
        TurnStartedMsg,
        EventMsg,
        NarrationMsg,
        PerceptionMsg,
        SuggestionsMsg,
        GameOverMsg,
        TurnEndedMsg,
        ErrorMsg,
    ],
    Field(discriminator="type"),
]

_SERVER_ADAPTER: TypeAdapter[ServerMessage] = TypeAdapter(ServerMessage)


def server_to_json(message: ServerMessage) -> str:
    return _SERVER_ADAPTER.dump_json(message).decode()


# ------------------------------------------------------------- client → server


class IntentMsg(BaseModel):
    """Free text, a picked suggestion, or a click-generated action — all plain
    intent text with no authority; the server feeds it to submit_intent."""

    type: Literal["intent"] = "intent"
    text: str


class LookMsg(BaseModel):
    type: Literal["look"] = "look"


class SetHintsMsg(BaseModel):
    type: Literal["set_hints"] = "set_hints"
    on: bool


class DebugSetPropMsg(BaseModel):
    """Debug-only: overwrite a prop (a real committed system event, like the
    CLI's /set). Honored only when the server runs with --debug."""

    type: Literal["debug_set_prop"] = "debug_set_prop"
    entity_id: str
    key: str
    value: PropValue


ClientMessage = Annotated[
    Union[
        IntentMsg,
        LookMsg,
        SetHintsMsg,
        DebugSetPropMsg,
    ],
    Field(discriminator="type"),
]

_CLIENT_ADAPTER: TypeAdapter[ClientMessage] = TypeAdapter(ClientMessage)


def client_from_json(payload: str | bytes) -> ClientMessage:
    return _CLIENT_ADAPTER.validate_json(payload)


# ---------------------------------------------------------------- REST payloads


class ScenarioInfo(BaseModel):
    id: str  # file stem, used to start a game
    name: str


class SaveInfo(BaseModel):
    slot: str  # opaque save identifier used to resume
    # The scenario the save's log replays against (`SaveFile.bind_scenario`).
    # "" for a pre-stamp save whose scenario can no longer be determined —
    # such a slot can be listed but not resumed.
    scenario: str = ""
    events: int


class CreateSessionRequest(BaseModel):
    scenario: str
    save: str | None = None  # None → ephemeral; a slot → persistent SQLite save


class CreateSessionResponse(BaseModel):
    session_id: str
