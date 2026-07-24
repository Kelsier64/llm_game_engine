"""Runtime adapter: drop a generated character into a live game.

This is the seam a future Director would use to introduce a character mid-story
— it is a pure function of (engine, spec, agent), not tied to the CLI.
"""

from __future__ import annotations

from pydantic_ai import Agent

from engine.agents.memory import MemoryStore
from engine.agents.npc import NpcMind
from engine.api import GameEngine
from engine.core.effects import CreateEntity
from engine.core.entity import Entity
from engine.gen.spec import EntitySpec, spec_to_entity
from engine.llm.schemas import NpcDecision


def spawn_npc(
    engine: GameEngine,
    spec: EntitySpec,
    decision_agent: Agent[None, NpcDecision],
) -> Entity:
    """Create the character as a committed, published event and attach its mind.

    Goes through `apply_effects` (not `world.commit`), so perception, wake-ups,
    the death rule and the save file all see the arrival. The character then
    acts through the same pipeline as every other NPC.
    """
    entity = spec_to_entity(spec)
    engine.apply_effects(
        [CreateEntity(entity=entity)],
        note=f"{entity.name} arrives.",
        location_id=entity.location_id,
    )

    memory = None
    if spec.mind is not None:
        memory = MemoryStore(
            long_term=list(spec.mind.long_term),
            short_term=list(spec.mind.plans),
        )
    engine.attach_npc(NpcMind(spec.id, decision_agent, memory))
    return engine.world.get(spec.id)
