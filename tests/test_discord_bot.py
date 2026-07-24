"""Pure-helper tests for the Discord frontend.

The bot's turn plumbing needs a live Discord connection, but the text-shaping
and channel-naming helpers are pure and worth pinning down — they guard the
2000-char message limit and the channel-name rules.
"""

from __future__ import annotations

from pydantic_ai import Agent
from pydantic_ai.models.test import TestModel

from engine.agents.suggest import ActionSuggester
from engine.api import GameEngine
from engine.core.world import WorldState
from engine.io.discord_bot import (
    GameSession,
    SuggestionButton,
    build_bot,
    channel_slug,
    chunk_text,
    truncate,
)
from engine.llm.schemas import ActionSuggestions

from .test_pipeline import PICKUP, make_agents, proposer_stub


def test_chunk_text_keeps_short_text_whole():
    assert chunk_text("a short line") == ["a short line"]


def test_chunk_text_empty_is_no_messages():
    assert chunk_text("   ") == []


def test_chunk_text_respects_limit():
    text = "\n".join("x" * 100 for _ in range(60))  # ~6000 chars
    chunks = chunk_text(text, limit=2000)
    assert len(chunks) > 1
    assert all(len(c) <= 2000 for c in chunks)
    # No content lost and no lines merged across a break incorrectly.
    assert "".join(c.replace("\n", "") for c in chunks) == text.replace("\n", "")


def test_chunk_text_hard_splits_a_giant_line():
    chunks = chunk_text("y" * 4500, limit=2000)
    assert [len(c) for c in chunks] == [2000, 2000, 500]


def test_truncate_adds_ellipsis_when_over():
    assert truncate("hello world", 8) == "hello w…"
    assert truncate("hello", 8) == "hello"


def test_channel_slug_is_valid_discord_name():
    slug = channel_slug("Manor House!", 12345)
    assert slug == "game-manor-house-2345"
    # lowercase, only word chars and dashes
    assert slug == slug.lower()
    assert all(ch.isalnum() or ch == "-" for ch in slug)


# ------------------------------------------------- offline turn integration


class _FakeMessage:
    def __init__(self) -> None:
        self.edited = False

    async def edit(self, **_kwargs) -> None:
        self.edited = True


class _FakeTyping:
    async def __aenter__(self) -> "_FakeTyping":
        return self

    async def __aexit__(self, *_exc) -> bool:
        return False


class _FakeChannel:
    """Records what the bot would post — no network, no Discord."""

    def __init__(self, channel_id: int = 999) -> None:
        self.id = channel_id
        self.sent: list[dict] = []

    def typing(self) -> _FakeTyping:
        return _FakeTyping()

    async def send(self, content=None, *, embed=None, view=None) -> _FakeMessage:
        self.sent.append({"content": content, "embed": embed, "view": view})
        return _FakeMessage()


def _stub_engine(world: WorldState, options: list[str]) -> GameEngine:
    engine = GameEngine(world, make_agents(proposer_stub(PICKUP)), player_id="hero")
    suggester = ActionSuggester(
        Agent(
            TestModel(custom_output_args={"options": options}),
            output_type=ActionSuggestions,
        )
    )
    engine.attach_suggester(suggester)
    return engine


async def test_run_intent_posts_narration_and_button_menu(world: WorldState):
    options = ["walk to the castle", "look around"]
    engine = _stub_engine(world, options)
    session = GameSession(engine=engine, player_id="hero", scenario="test")
    bot = build_bot()
    channel = _FakeChannel()

    await bot.run_intent(session, channel, "pick up the sword")

    # The success narration was posted…
    assert any(m["content"] == "敘事。" for m in channel.sent)
    # …and the suggestions arrived as a button menu matching suggest_actions.
    menu = next(m for m in channel.sent if m["view"] is not None)
    buttons = [c for c in menu["view"].children if isinstance(c, SuggestionButton)]
    assert [b.intent for b in buttons] == options
    assert session.active_view is menu["view"]


async def test_new_turn_retires_the_previous_menu(world: WorldState):
    engine = _stub_engine(world, ["look around"])
    session = GameSession(engine=engine, player_id="hero", scenario="test")
    bot = build_bot()
    channel = _FakeChannel()

    await bot.run_intent(session, channel, "pick up the sword")
    first_view = session.active_view
    assert first_view is not None

    await bot.run_intent(session, channel, "wait")

    # The stale menu was disabled so its buttons can't replay next turn.
    assert all(c.disabled for c in first_view.children)
    assert session.active_view is not first_view


async def test_hints_off_yields_no_button_menu(world: WorldState):
    engine = _stub_engine(world, ["look around"])
    session = GameSession(
        engine=engine, player_id="hero", scenario="test", hints=False
    )
    bot = build_bot()
    channel = _FakeChannel()

    await bot.run_intent(session, channel, "pick up the sword")

    assert all(m["view"] is None for m in channel.sent)
    assert session.active_view is None
