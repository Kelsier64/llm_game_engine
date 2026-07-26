"""Render an actor's view of the world as text for LLM prompts.

The LLM only ever sees this semantic layer; tile coordinates appear as plain
references so effects can target them, but reasoning happens over names.
"""

from __future__ import annotations

from engine.core.entity import PropValue
from engine.core.prop_classes import PRONOUNS_KEY
from engine.core.world import WorldState
from engine.resolve.visibility import (
    status_flags,
    visible_contents,
    visible_entities,
)


def fmt_prop_value(value: PropValue) -> str:
    """Display a prop value. Numeric props are stored as float (modify_num /
    transfer_num arithmetic), but a whole number should read as `coins=14`,
    not `coins=14.0` — both to the player and in the snapshot fed to the LLM."""
    if isinstance(value, float) and not isinstance(value, bool) and value.is_integer():
        return str(int(value))
    return str(value)


def render_actor_view(world: WorldState, actor_id: str) -> str:
    actor = world.get(actor_id)
    if actor.location_id is None or actor.tile is None:
        return f"You are {actor.name} (id: {actor.id}), currently nowhere."

    loc = world.space.location(actor.location_id)
    self_pron = actor.props.get(PRONOUNS_KEY)
    lines: list[str] = [
        f"Game time: {world.clock.now:%Y-%m-%d %H:%M}",
        f"You are {actor.name} (id: {actor.id}"
        + (f", {self_pron}" if isinstance(self_pron, str) else "")
        + f"). {actor.description}".rstrip(),
        f"Location: {loc.name} (id: {loc.id}) — {loc.description} "
        f"You are standing at {actor.tile}.",
    ]

    if loc.landmarks:
        lines.append("Landmarks:")
        for lm in loc.landmarks.values():
            desc = f" — {lm.description}" if lm.description else ""
            lines.append(f"- {lm.name} at {lm.anchor}{desc}")

    if loc.exits:
        lines.append("Exits:")
        for ex in loc.exits.values():
            target = world.space.location(ex.to_location)
            lines.append(
                f"- {ex.name} at {ex.position} → {target.name}"
                f" (location id: {ex.to_location}, arrival tile {ex.arrival})"
            )

    # Which entities are listed, which of their props show, and whether their
    # contents are revealed are all `resolve/visibility.py`'s call — the same
    # rules the structured scene projection renders for the 2D client.
    others = visible_entities(world, actor_id)
    if others:
        lines.append("Entities you can see:")
        for e in others:
            desc = f", {e.description}" if e.description else ""
            flags = status_flags(world, e)
            flag = (", " + ", ".join(flags)) if flags else ""
            lines.append(f"- {e.name} (id: {e.id}, {e.kind}{flag}) at {e.tile}{desc}")
            for c in visible_contents(world, e):
                cdesc = f", {c.description}" if c.description else ""
                lines.append(f"    · contains {c.name} (id: {c.id}){cdesc}")

    held = world.contents(actor_id)
    if held:
        lines.append("You are carrying:")
        for e in held:
            lines.append(f"- {e.name} (id: {e.id})")
    else:
        lines.append("You are carrying nothing.")

    if actor.props:
        props = ", ".join(
            f"{k}={fmt_prop_value(v)}"
            + (f" ({actor.prop_meta[k]})" if k in actor.prop_meta else "")
            for k, v in sorted(actor.props.items())
        )
        lines.append(f"Your status: {props}")

    return "\n".join(lines)


def render_recent_events(world: WorldState, actor_id: str, limit: int = 6) -> str:
    """The last few observable events at the actor's location, oldest first.

    This is the conversational context: without it the proposer reads every
    utterance in a vacuum and mistakes an answer for a question.
    """
    actor = world.get(actor_id)
    if actor.location_id is None:
        return ""

    rendered: list[str] = []
    for event in world.log.at_location(actor.location_id):
        parts: list[str] = []
        if event.note:
            parts.append(f"[{event.game_time:%m-%d %H:%M}] {event.note}")
        for effect in event.effects:
            if effect.type == "speak":
                speaker = world.entities.get(effect.entity_id)
                name = speaker.name if speaker else effect.entity_id
                me = " (you)" if effect.entity_id == actor_id else ""
                parts.append(f'{name}{me} said: "{effect.utterance}"')
        if parts:
            rendered.append("\n".join(parts))
    return "\n".join(rendered[-limit:])
