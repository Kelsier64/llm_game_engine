"""Render an actor's view of the world as text for LLM prompts.

The LLM only ever sees this semantic layer; tile coordinates appear as plain
references so effects can target them, but reasoning happens over names.
"""

from __future__ import annotations

from engine.core.world import WorldState


def render_actor_view(world: WorldState, actor_id: str) -> str:
    actor = world.get(actor_id)
    if actor.location_id is None or actor.tile is None:
        return f"你是 {actor.name}（id: {actor.id}），目前不在任何地點。"

    loc = world.space.location(actor.location_id)
    lines: list[str] = [
        f"遊戲時間：{world.clock.now:%Y-%m-%d %H:%M}",
        f"你是 {actor.name}（id: {actor.id}）。{actor.description}".rstrip(),
        f"所在地點:{loc.name}（id: {loc.id}）— {loc.description} 你站在 {actor.tile}。",
    ]

    if loc.landmarks:
        lines.append("地標：")
        for lm in loc.landmarks.values():
            desc = f" — {lm.description}" if lm.description else ""
            lines.append(f"- {lm.name} 位於 {lm.anchor}{desc}")

    if loc.exits:
        lines.append("出口：")
        for ex in loc.exits.values():
            target = world.space.location(ex.to_location)
            lines.append(
                f"- {ex.name} 位於 {ex.position} → {target.name}"
                f"（location id: {ex.to_location}，到達格 {ex.arrival}）"
            )

    others = [e for e in world.entities_at(loc.id) if e.id != actor_id]
    if others:
        lines.append("你看得見的實體：")
        for e in others:
            desc = f"，{e.description}" if e.description else ""
            lines.append(f"- {e.name}（id: {e.id}，{e.kind}）位於 {e.tile}{desc}")

    held = world.contents(actor_id)
    if held:
        lines.append("你身上的東西：")
        for e in held:
            lines.append(f"- {e.name}（id: {e.id}）")
    else:
        lines.append("你身上沒有東西。")

    if actor.props:
        props = "、".join(f"{k}={v}" for k, v in sorted(actor.props.items()))
        lines.append(f"你的狀態：{props}")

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
                me = "（你）" if effect.entity_id == actor_id else ""
                parts.append(f"{name}{me}說:「{effect.utterance}」")
        if parts:
            rendered.append("\n".join(parts))
    return "\n".join(rendered[-limit:])
