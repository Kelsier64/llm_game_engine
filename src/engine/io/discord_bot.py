"""Discord frontend: one game per channel, driven by the same GameEngine.

`/new` spins up a fresh channel and starts a game in it. Each turn the bot
posts the scene, then offers the small-model action suggestions as buttons —
tapping one submits it as an intent. Free-text play is preserved three ways:
plain messages in the channel, the `/act` command, and the buttons are never
required. Every input path lands on `GameEngine.submit_intent`, so the
"LLM proposes, engine adjudicates" invariant holds here exactly as in the CLI.

Run: uv run python -m engine.io.discord_bot   (needs DISCORD_BOT_TOKEN in .env)

Setup notes:
- Invite the bot with scopes `bot` + `applications.commands` and the
  permissions Manage Channels, Send Messages, Embed Links.
- Enable the "Message Content Intent" in the Developer Portal for plain typed
  play. Even without it, the buttons and `/act` keep the game fully playable.
"""

from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

from engine.api import GameEngine
from engine.io.cli import build_engine
from engine.resolve.view import render_actor_view

SCENARIOS_DIR = Path("scenarios")
DEFAULT_SCENARIO = "tavern"
_MSG_LIMIT = 2000
_EMBED_LIMIT = 4096
_BUTTON_LABEL_LIMIT = 80


# ------------------------------------------------------------------ pure utils


def chunk_text(text: str, limit: int = _MSG_LIMIT) -> list[str]:
    """Split text into Discord-sendable chunks, preferring newline breaks.

    A single line longer than the limit is hard-split; everything else stays
    whole so prose and observation lists don't get sliced mid-word.
    """
    text = text.strip()
    if not text:
        return []
    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > limit:
            head, line = line[:limit], line[limit:]
            if current:
                chunks.append(current)
                current = ""
            chunks.append(head)
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            chunks.append(current)
            current = line
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


def truncate(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def channel_slug(scenario: str, salt: int) -> str:
    """A valid Discord channel name: lowercase, dash-separated, unique-ish."""
    base = re.sub(r"[^a-z0-9]+", "-", f"game-{scenario}".lower()).strip("-")
    return f"{base[:80]}-{salt % 10000:04d}"


def available_scenarios() -> list[str]:
    return sorted(p.stem for p in SCENARIOS_DIR.glob("*.yaml"))


# ---------------------------------------------------------------- game session


@dataclass
class GameSession:
    engine: GameEngine
    player_id: str
    scenario: str
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    suggestions: list[str] = field(default_factory=list)
    hints: bool = True
    active_view: "SuggestionView | None" = None
    over: bool = False


# ------------------------------------------------------------------- rendering


async def send_text(channel: discord.abc.Messageable, text: str) -> None:
    for chunk in chunk_text(text):
        await channel.send(chunk)


def scene_embed(session: GameSession) -> discord.Embed:
    view = render_actor_view(session.engine.world, session.player_id)
    body = f"```\n{truncate(view, _EMBED_LIMIT - 8)}\n```"
    return discord.Embed(
        title=f"🎲 {session.scenario}",
        description=body,
        color=discord.Color.dark_gold(),
    )


async def post_observations(channel: discord.abc.Messageable, session: GameSession) -> None:
    lines = list(session.engine.perception.drain(session.player_id))
    if lines:
        await send_text(channel, "\n".join(f"※ {line}" for line in lines))


# --------------------------------------------------------------------- buttons


class SuggestionButton(discord.ui.Button["SuggestionView"]):
    def __init__(self, intent: str, index: int) -> None:
        super().__init__(
            style=discord.ButtonStyle.secondary,
            label=truncate(f"{index}. {intent}", _BUTTON_LABEL_LIMIT),
        )
        self.intent = intent

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        await self.view.pick(interaction, self.intent)


class SuggestionView(discord.ui.View):
    """The per-turn action menu. Picking a button submits its intent; the menu
    then disables itself so a stale suggestion can't be replayed next turn."""

    def __init__(self, bot: "GameBot", channel_id: int, suggestions: list[str]) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.channel_id = channel_id
        self.message: discord.Message | None = None
        for i, intent in enumerate(suggestions, 1):
            self.add_item(SuggestionButton(intent, i))

    async def retire(self) -> None:
        for child in self.children:
            child.disabled = True  # type: ignore[attr-defined]
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass
        self.stop()

    async def pick(self, interaction: discord.Interaction, intent: str) -> None:
        session = self.bot.sessions.get(self.channel_id)
        if session is None or session.over:
            await interaction.response.send_message(
                "This game has ended.", ephemeral=True
            )
            return
        if session.lock.locked():
            await interaction.response.send_message(
                "A previous action is still resolving — one moment.", ephemeral=True
            )
            return
        # Ack + disable the menu in one edit (well within the 3s window); the
        # turn itself runs afterward and posts to the channel.
        for child in self.children:
            child.disabled = True  # type: ignore[attr-defined]
        await interaction.response.edit_message(view=self)
        self.stop()
        await self.bot.run_intent(session, interaction.channel, intent, retire=False)


# ------------------------------------------------------------------------- bot


class GameBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        # Privileged: needed to read plain typed intents. Buttons and /act work
        # without it, so the game is playable even if this stays off.
        intents.message_content = True
        super().__init__(command_prefix=commands.when_mentioned, intents=intents)
        self.sessions: dict[int, GameSession] = {}

    async def setup_hook(self) -> None:
        await self.tree.sync()

    # -- turn plumbing ------------------------------------------------------

    async def start_game(
        self, session: GameSession, channel: discord.abc.Messageable
    ) -> None:
        async with session.lock:
            async with channel.typing():
                await session.engine.catch_up_npcs()
                await channel.send(embed=scene_embed(session))
                await post_observations(channel, session)
            await self._post_suggestions(session, channel)

    async def run_intent(
        self,
        session: GameSession,
        channel: discord.abc.Messageable,
        intent: str,
        *,
        retire: bool = True,
    ) -> None:
        intent = intent.strip()
        if not intent or session.over:
            return
        async with session.lock:
            if retire and session.active_view is not None:
                await session.active_view.retire()
                session.active_view = None
            async with channel.typing():
                result = await session.engine.submit_intent(session.player_id, intent)
                # The failure narration is the in-world explanation; result
                # .problems are model-facing jargon and stay hidden, same as
                # the CLI.
                await send_text(channel, result.narration)
                await session.engine.catch_up_npcs()
                await post_observations(channel, session)
                if session.engine.world.get(session.player_id).props.get("dead"):
                    session.over = True
                    await channel.send(
                        "💀 **You have fallen. This is where the journey ends.**"
                    )
                    return
            await self._post_suggestions(session, channel)

    async def _post_suggestions(
        self, session: GameSession, channel: discord.abc.Messageable
    ) -> None:
        if session.active_view is not None:
            await session.active_view.retire()
            session.active_view = None
        session.suggestions = (
            await session.engine.suggest_actions(session.player_id)
            if session.hints
            else []
        )
        if not session.suggestions:
            await channel.send(
                "_What do you do? Type your action, or use `/act <action>`._"
            )
            return
        view = SuggestionView(self, channel.id, session.suggestions)
        view.message = await channel.send(
            "**What do you do?** Tap a suggestion, or just type your own action.",
            view=view,
        )
        session.active_view = view


def build_bot() -> GameBot:
    bot = GameBot()

    @bot.event
    async def on_ready() -> None:
        # Guild-scoped sync makes the commands show up instantly for testing;
        # the global sync in setup_hook is the durable one.
        for guild in bot.guilds:
            bot.tree.copy_global_to(guild=guild)
            await bot.tree.sync(guild=guild)
        print(f"Logged in as {bot.user} — {len(bot.guilds)} guild(s).")

    @bot.event
    async def on_message(message: discord.Message) -> None:
        if message.author.bot:
            return
        session = bot.sessions.get(message.channel.id)
        if session is None or session.over:
            return
        if message.content.startswith("/"):  # a mistyped slash command, not intent
            return
        await bot.run_intent(session, message.channel, message.content)

    async def scenario_autocomplete(
        interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        return [
            app_commands.Choice(name=name, value=name)
            for name in available_scenarios()
            if current.lower() in name.lower()
        ][:25]

    @bot.tree.command(description="Start a new game in a fresh channel.")
    @app_commands.describe(scenario="Which world to play (default: tavern).")
    @app_commands.autocomplete(scenario=scenario_autocomplete)
    async def new(
        interaction: discord.Interaction, scenario: str = DEFAULT_SCENARIO
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "Start a game from within a server, not a DM.", ephemeral=True
            )
            return
        path = SCENARIOS_DIR / f"{scenario}.yaml"
        if not path.exists():
            choices = ", ".join(available_scenarios()) or "(none found)"
            await interaction.response.send_message(
                f"No scenario named `{scenario}`. Available: {choices}.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            channel = await interaction.guild.create_text_channel(
                name=channel_slug(scenario, interaction.id),
                category=getattr(interaction.channel, "category", None),
                topic=f"{scenario} — started by {interaction.user.display_name}",
            )
        except discord.Forbidden:
            await interaction.followup.send(
                "I need the **Manage Channels** permission to open a game channel.",
                ephemeral=True,
            )
            return

        engine, player_id = build_engine(str(path), None)
        session = GameSession(engine=engine, player_id=player_id, scenario=scenario)
        bot.sessions[channel.id] = session
        await interaction.followup.send(
            f"Your game is ready in {channel.mention}.", ephemeral=True
        )
        await channel.send(
            f"{interaction.user.mention} — welcome. Your adventure in "
            f"**{scenario}** begins."
        )
        await bot.start_game(session, channel)

    @bot.tree.command(description="Take an action (free-text intent).")
    @app_commands.describe(action="What you want to do.")
    async def act(interaction: discord.Interaction, action: str) -> None:
        session = bot.sessions.get(interaction.channel_id)
        if session is None:
            await interaction.response.send_message(
                "No game here. Start one with `/new`.", ephemeral=True
            )
            return
        if session.over:
            await interaction.response.send_message(
                "This game has ended.", ephemeral=True
            )
            return
        await interaction.response.send_message(f"➤ {truncate(action, 200)}")
        await bot.run_intent(session, interaction.channel, action)

    @bot.tree.command(description="Re-render the current scene.")
    async def look(interaction: discord.Interaction) -> None:
        session = bot.sessions.get(interaction.channel_id)
        if session is None:
            await interaction.response.send_message(
                "No game here. Start one with `/new`.", ephemeral=True
            )
            return
        await interaction.response.send_message(embed=scene_embed(session))

    @bot.tree.command(description="Turn action suggestions on or off.")
    @app_commands.describe(state="on or off")
    @app_commands.choices(
        state=[
            app_commands.Choice(name="on", value="on"),
            app_commands.Choice(name="off", value="off"),
        ]
    )
    async def hints(
        interaction: discord.Interaction, state: app_commands.Choice[str]
    ) -> None:
        session = bot.sessions.get(interaction.channel_id)
        if session is None:
            await interaction.response.send_message(
                "No game here. Start one with `/new`.", ephemeral=True
            )
            return
        session.hints = state.value == "on"
        if not session.hints and session.active_view is not None:
            await session.active_view.retire()
            session.active_view = None
        await interaction.response.send_message(
            f"Action suggestions are now **{state.value}**.", ephemeral=True
        )

    @bot.tree.command(description="End the game in this channel.")
    async def end(interaction: discord.Interaction) -> None:
        session = bot.sessions.pop(interaction.channel_id, None)
        if session is None:
            await interaction.response.send_message(
                "No game to end here.", ephemeral=True
            )
            return
        session.over = True
        if session.active_view is not None:
            await session.active_view.retire()
        await interaction.response.send_message(
            "Game ended. This channel can be deleted whenever you like."
        )

    return bot


def main() -> None:
    load_dotenv()
    token = os.getenv("DISCORD_BOT_TOKEN")
    if not token:
        raise RuntimeError("Missing DISCORD_BOT_TOKEN — add it to your .env file.")
    build_bot().run(token)


if __name__ == "__main__":
    main()
