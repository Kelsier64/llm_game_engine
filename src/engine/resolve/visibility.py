"""What an actor may know about the world — the single source of visibility.

Two consumers render the same knowledge in different shapes: `resolve/view.py`
serializes it as *text* for the LLM, `io/web/projection.py` as *structured data*
for the 2D renderer. They must never disagree — a rule enforced in only one of
them is either a leak (the picture shows what the words hide) or a blind spot
(the words mention what the picture omits).

So the rules live here, once:

- You see the entities standing in your location, never those elsewhere.
- You see into an open, non-character container one level deep. A locked one
  hides its contents; a *character's* inventory is always private — you don't
  see into someone's pockets by looking at them.
- Off another entity you read only the whitelisted props
  (`world.prop_classes.visible`: status flags, pronouns, a sprite hint) — never
  hp, coins, or scenario bookkeeping.

Your *own* entity is exempt: an actor knows their own props in full.
"""

from __future__ import annotations

from engine.core.entity import KIND_CHARACTER, Entity, PropValue
from engine.core.prop_classes import SPRITE_KEY
from engine.core.world import WorldState


def visible_entities(world: WorldState, actor_id: str) -> list[Entity]:
    """The other entities the actor can see from where they stand."""
    actor = world.get(actor_id)
    if actor.location_id is None:
        return []
    return [e for e in world.entities_at(actor.location_id) if e.id != actor_id]


def reveals_contents(world: WorldState, entity: Entity) -> bool:
    """Whether looking at this entity shows what is inside it."""
    return entity.kind != KIND_CHARACTER and not world.prop_classes.is_locked(entity)


def visible_contents(world: WorldState, entity: Entity) -> list[Entity]:
    """What is inside, if it can be seen at all — one level deep, never nested."""
    return world.contents(entity.id) if reveals_contents(world, entity) else []


def visible_props(world: WorldState, entity: Entity) -> dict[str, PropValue]:
    """The props of another entity an observer may read."""
    allowed = world.prop_classes.visible
    return {k: v for k, v in entity.props.items() if k in allowed}


def status_flags(world: WorldState, entity: Entity) -> list[str]:
    """The visible props as short human-readable flags, for the text view.

    Derived from the same whitelist as `visible_props`, so a scenario-declared
    restraint condition shows up in prose without a second declaration. Boolean
    props read as their key ("dead", "locked"); valued ones as the value alone
    ("she/her"), which is how pronouns want to read. `sprite` is dropped: it is
    a renderer hint with no meaning in the fiction, and an asset name in the
    prose is noise the LLM would try to interpret.
    """
    flags: list[str] = []
    for key in sorted(visible_props(world, entity)):
        if key == SPRITE_KEY:
            continue
        value = entity.props[key]
        if isinstance(value, bool):
            if value:
                flags.append(key)
        elif value not in ("", None):
            flags.append(str(value))
    return flags
