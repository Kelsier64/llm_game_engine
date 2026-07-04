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
from engine.api import GameEngine
from engine.core.entity import KIND_CHARACTER
from engine.core.world import WorldState
from engine.io.persistence import SaveFile
from engine.io.scenario import load_scenario
from engine.llm.models import azure_model
from engine.resolve.pipeline import build_agents
from engine.resolve.view import render_actor_view


def build_engine(scenario_path: str, save_path: str | None) -> tuple[GameEngine, str]:
    scenario = load_scenario(scenario_path)
    save = None
    if save_path:
        save = SaveFile(save_path)
        events = save.load_events()
    else:
        events = []

    if events:
        world = WorldState.replay(scenario.space, events, scenario.start_time)
        print(f"讀取存檔:{len(events)} 個事件已重放。")
    else:
        world = WorldState.genesis(
            scenario.space, scenario.entities, scenario.start_time
        )

    agents = build_agents(
        proposer_model=azure_model("medium"),
        narrator_model=azure_model("medium"),
        plausibility_model=azure_model("small"),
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
    return engine, scenario.player_id


def print_observations(engine: GameEngine, player_id: str) -> None:
    for line in engine.perception.drain(player_id):
        print(f"※ {line}")


async def play(engine: GameEngine, player_id: str) -> None:
    print("=" * 60)
    print(render_actor_view(engine.world, player_id))
    print("=" * 60)
    print("輸入你想做的任何事。指令:/look 重看環境、/quit 離開。\n")

    await engine.catch_up_npcs()
    print_observations(engine, player_id)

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

        result = await engine.submit_intent(player_id, text)
        print(result.narration)
        if not result.ok:
            for problem in result.problems:
                print(f"  ({problem})")
        await engine.catch_up_npcs()  # NPCs live through the time you spent
        print_observations(engine, player_id)
        print()

    print("再見。")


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
