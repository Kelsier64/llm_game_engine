"""First renderer: a terminal play loop.

Usage: uv run python -m engine.io.cli scenarios/demo.yaml [--save saves/demo.db]
"""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from engine.agents.director import Director, build_director_agent
from engine.agents.memory import MemoryStore
from engine.agents.npc import NpcMind, build_decision_agent
from engine.agents.suggest import ActionSuggester, build_suggester_agent
from engine.api import GameEngine
from engine.core.entity import KIND_CHARACTER
from engine.core.world import ApplyError, WorldState
from engine.gen.generate import (
    GenerationFailed,
    build_character_agent,
    generate_character,
)
from engine.gen.spawn import spawn_npc
from engine.io.persistence import SaveFile
from engine.io.scenario import load_scenario
from engine.llm.models import azure_model
from engine.resolve.pipeline import build_agents
from engine.resolve.view import fmt_prop_value, render_actor_view


def build_engine(scenario_path: str, save_path: str | None) -> tuple[GameEngine, str]:
    scenario = load_scenario(scenario_path)
    save = None
    if save_path:
        save = SaveFile(save_path)
        # Stamp (or verify) the scenario this log belongs to, so a lobby can
        # offer "continue" without guessing and a wrong pairing fails loudly
        # instead of replaying onto a foreign genesis.
        save.bind_scenario(Path(scenario_path).stem)
        events = save.load_events()
    else:
        events = []

    if events:
        world = WorldState.replay(
            scenario.space, events, scenario.start_time, scenario.prop_classes
        )
        print(f"Save loaded: {len(events)} events replayed.")
    else:
        world = WorldState.genesis(
            scenario.space,
            scenario.entities,
            scenario.start_time,
            scenario.prop_classes,
        )

    agents = build_agents(
        proposer_model=azure_model("medium"),
        narrator_model=azure_model("medium"),
        plausibility_model=azure_model("small"),
        contest_model=azure_model("small"),
    )
    engine = GameEngine(world, agents, save=save, player_id=scenario.player_id)

    decision_agent = build_decision_agent(azure_model("small"))
    for entity in world.entities.values():
        if entity.kind == KIND_CHARACTER and entity.id != scenario.player_id:
            seed = scenario.npc_seeds.get(entity.id)
            memory = (
                MemoryStore(long_term=seed.long_term, short_term=seed.plans)
                if seed
                else None
            )
            engine.attach_npc(NpcMind(entity.id, decision_agent, memory))
    engine.attach_director(Director(build_director_agent(azure_model("large"))))
    engine.attach_suggester(
        ActionSuggester(build_suggester_agent(azure_model("small")))
    )
    return engine, scenario.player_id


def print_observations(engine: GameEngine, player_id: str) -> None:
    for line in engine.perception.drain(player_id):
        print(f"※ {line}")


async def print_suggestions(engine: GameEngine, player_id: str) -> list[str]:
    """Print the numbered action menu and return the list backing it, so a
    later digit can be mapped to the intent it stands for."""
    suggestions = await engine.suggest_actions(player_id)
    for i, option in enumerate(suggestions, 1):
        print(f"  {i}. {option}")
    return suggestions


def resolve_pick(text: str, suggestions: list[str]) -> str | None:
    """Map a bare digit to the matching suggestion, or None to fall through.

    Only a single-character digit within range counts as a pick: "10", "0",
    an out-of-range digit, or any digit when nothing is on offer are all
    plausible-enough free text and go to the proposer unchanged.
    """
    if len(text) == 1 and text.isdigit():
        index = int(text)
        if 1 <= index <= len(suggestions):
            return suggestions[index - 1]
    return None


def parse_prop_value(raw: str) -> str | int | float | bool:
    if raw.lower() in ("true", "false"):
        return raw.lower() == "true"
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        return float(raw)
    except ValueError:
        return raw


def handle_prop_command(engine: GameEngine, text: str) -> None:
    """`/props <entity_id>` inspects props; `/set <entity_id> <key> <value>`
    creates or overwrites one (a committed system event, so it replays)."""
    parts = text.split()
    try:
        if parts[0] == "/props":
            entity = engine.world.get(parts[1])
            shown = (
                ", ".join(f"{k}={fmt_prop_value(v)}" for k, v in entity.props.items())
                or "(none)"
            )
            print(f"{entity.name} ({entity.id}) props: {shown}")
        else:  # /set
            _, entity_id, key, raw = parts[0], parts[1], parts[2], " ".join(parts[3:])
            if not raw:
                raise IndexError
            event = engine.set_prop(entity_id, key, parse_prop_value(raw))
            entity = engine.world.get(entity_id)
            print(f"({entity.name}.{key} → {entity.props[key]!r}, seq={event.seq})")
    except IndexError:
        print("(usage: /props <entity_id>; /set <entity_id> <key> <value>)")
    except (KeyError, ApplyError) as e:
        print(f"({e.args[0]})")


async def handle_spawn_command(engine: GameEngine, player_id: str, text: str) -> None:
    """`/spawn <brief>` generates a new character and drops it into the
    player's current location — the runtime side of scenario generation."""
    brief = text[len("/spawn"):].strip()
    if not brief:
        print("(usage: /spawn <description of the character to bring in>)")
        return
    location_id = engine.world.get(player_id).location_id
    if location_id is None:
        print("(there is no scene here for someone to walk into)")
        return

    char_agent = build_character_agent(azure_model("medium"))
    decision_agent = build_decision_agent(azure_model("small"))
    print(f"Conjuring a newcomer: {brief!r}...")
    try:
        spec = await generate_character(char_agent, brief, engine.world, location_id)
    except GenerationFailed as e:
        print("(could not create a valid character:)")
        for problem in e.problems:
            print(f"   - {problem}")
        return
    entity = spawn_npc(engine, spec, decision_agent)
    print(f"{entity.name} ({entity.id}) steps into the scene.")
    # Let the newcomer and the people already here react to the arrival now,
    # rather than freezing until the player's next action.
    await engine.catch_up_npcs()


async def play(engine: GameEngine, player_id: str) -> None:
    # NPCs act first, so the opening view reflects where everyone actually is
    # (an NPC may have walked off during the catch-up).
    await engine.catch_up_npcs()
    print("=" * 60)
    print(render_actor_view(engine.world, player_id))
    print("=" * 60)
    print_observations(engine, player_id)
    print(
        "Type anything you want to do, or a number to pick a suggested "
        "action. Commands: /look to re-render the scene, /props <id> to "
        "inspect props, /set <id> <key> <value> to change one, /spawn "
        "<brief> to bring a new character into the scene, /hints on|off to "
        "toggle action suggestions, /quit to leave.\n"
    )

    hints = True
    suggestions: list[str] = []
    if hints:
        suggestions = await print_suggestions(engine, player_id)

    while True:
        try:
            text = (await asyncio.to_thread(input, "> ")).strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not text:
            continue
        if text == "/quit":
            break
        if text == "/look":
            print(render_actor_view(engine.world, player_id))
            continue
        if text.startswith("/hints"):
            arg = text[len("/hints"):].strip().lower()
            if arg in ("on", "off"):
                hints = arg == "on"
                if not hints:
                    suggestions = []  # stale digits must not fire later
                print(f"(action hints {arg})")
            else:
                state = "on" if hints else "off"
                print(f"(action hints are {state}; usage: /hints on|off)")
            continue
        if text.startswith("/props") or text.startswith("/set"):
            handle_prop_command(engine, text)
            continue
        if text.startswith("/spawn"):
            await handle_spawn_command(engine, player_id, text)
            print_observations(engine, player_id)
            if hints:
                suggestions = await print_suggestions(engine, player_id)
            continue

        picked = resolve_pick(text, suggestions)
        if picked is not None:
            print(f"→ {picked}")  # echo so the player sees what they chose
            text = picked

        result = await engine.submit_intent(player_id, text)
        # The failure narration is the player-facing, in-world explanation;
        # result.problems are the engine's correction signal to the model and
        # read as internal jargon ("add the matching effect…"), so they stay
        # out of the player's view.
        print(result.narration)
        await engine.catch_up_npcs()  # NPCs live through the time you spent
        print_observations(engine, player_id)
        if engine.world.get(player_id).props.get("dead"):
            print("You have fallen. This is where the journey ends.")
            break
        if hints:
            suggestions = await print_suggestions(engine, player_id)
        print()

    print("Farewell.")


def main() -> None:
    parser = argparse.ArgumentParser(description="LLM game engine CLI")
    parser.add_argument("scenario", help="path to a scenario YAML")
    parser.add_argument(
        "--save",
        default=None,
        help="save file path (default: saves/<scenario>.db)",
    )
    args = parser.parse_args()
    save_path = args.save or f"saves/{Path(args.scenario).stem}.db"

    engine, player_id = build_engine(args.scenario, save_path)
    asyncio.run(play(engine, player_id))


if __name__ == "__main__":
    main()
