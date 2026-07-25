"""Structured scene projection — the visibility twin of `resolve/view.py`.

`render_actor_view` serializes what the player may know as *text* for the LLM;
this serializes the same knowledge as *structured data* for the 2D renderer.
The two must agree on visibility, so the rules here deliberately mirror
view.py:53-84:

- Other characters' held items stay private; you don't see into pockets.
- A locked container hides its contents; an open, non-character container
  reveals them one level deep.
- Non-player entities expose only a small prop whitelist (status flags,
  pronouns, an optional sprite hint) — never the full prop dict, so hidden
  scenario state (coins, quest flags) and NPC hp never reach the wire.

Pure functions over `WorldState`; no FastAPI, no engine mutation. Unit-tested
directly against the `conftest.world` fixture.
"""

from __future__ import annotations

from engine.core.entity import KIND_CHARACTER, Entity
from engine.core.events import Event
from engine.core.world import WorldState
from engine.io.web.protocol import (
    EntityView,
    ExitView,
    LandmarkView,
    LocationView,
    PlayerView,
    SceneSnapshot,
)

# Props a non-player entity may reveal. Mirrors the flags render_actor_view
# shows (view.py:59-67) plus `sprite`, a passthrough visual hint. Deliberately
# excludes hp/hp_max: NPCs carry no visible HP bar (only the player does),
# matching the text view, which never prints another character's hp.
_VISIBLE_PROPS = ("dead", "locked", "immobilized", "bound", "pronouns", "sprite")


def _entity_view(world: WorldState, entity: Entity, *, reveal_contents: bool) -> EntityView:
    props = {k: entity.props[k] for k in _VISIBLE_PROPS if k in entity.props}
    prop_meta = {k: entity.prop_meta[k] for k in props if k in entity.prop_meta}

    contents: list[EntityView] | None = None
    # Same rule as view.py:73 — you can see into an open, non-character
    # container, but not a locked one or another character's inventory. Nested
    # contents are opaque (reveal_contents=False), matching the text view's
    # single level of "· contains …".
    if reveal_contents and entity.kind != KIND_CHARACTER and not entity.props.get("locked"):
        contents = [
            _entity_view(world, c, reveal_contents=False)
            for c in world.contents(entity.id)
        ]

    return EntityView(
        id=entity.id,
        kind=entity.kind,
        name=entity.name,
        description=entity.description,
        tags=sorted(entity.tags),
        tile=entity.tile,
        props=props,
        prop_meta=prop_meta,
        contents=contents,
    )


def project_scene(world: WorldState, player_id: str) -> SceneSnapshot:
    """The player's structured view of their current location."""
    player = world.get(player_id)
    if player.location_id is None or player.tile is None:
        raise ValueError(f"player {player_id!r} is not placed in a location")
    loc = world.space.location(player.location_id)

    location = LocationView(
        id=loc.id,
        name=loc.name,
        description=loc.description,
        width=loc.width,
        height=loc.height,
        blocked=sorted(loc.blocked),
        theme=getattr(loc, "theme", None),
    )

    landmarks = [
        LandmarkView(
            name=lm.name,
            description=lm.description,
            anchor=lm.anchor,
            sprite=getattr(lm, "sprite", None),
        )
        for lm in loc.landmarks.values()
    ]

    exits = [
        ExitView(
            name=ex.name,
            to_location=ex.to_location,
            to_name=(
                world.space.locations[ex.to_location].name
                if ex.to_location in world.space.locations
                else ex.to_location
            ),
            position=ex.position,
            arrival=ex.arrival,
        )
        for ex in loc.exits.values()
    ]

    entities = [
        _entity_view(world, e, reveal_contents=True)
        for e in world.entities_at(loc.id)
        if e.id != player_id
    ]

    inventory = [
        _entity_view(world, e, reveal_contents=True) for e in world.contents(player_id)
    ]

    return SceneSnapshot(
        game_time=world.clock.now,
        location=location,
        landmarks=landmarks,
        exits=exits,
        entities=entities,
        inventory=inventory,
        player=PlayerView(
            id=player.id,
            name=player.name,
            description=player.description,
            tile=player.tile,
            props=dict(player.props),
            prop_meta=dict(player.prop_meta),
        ),
    )


def event_visible(world: WorldState, player_id: str, event: Event) -> bool:
    """Whether the player may perceive an event, by location scope.

    Mirrors `EventLog.at_location` / `PerceptionService.on_event`: a global
    event (location_id is None — weather, time) reaches everyone; a scoped
    event reaches only characters currently in that location. Events elsewhere
    never touch the wire.
    """
    if event.location_id is None:
        return True
    player = world.entities.get(player_id)
    if player is None:
        return False
    if event.location_id == player.location_id:
        return True
    # A cross-location move commits with location_id = destination (the walker's
    # final room). But someone leaving the player's room walks out *through* it,
    # so the player should see them go — deem the event visible if any of its
    # move steps starts in the player's location. This matches the departure
    # salience already encoded in api._wake_listeners (which keys off the source
    # room), and lets the renderer animate the walk-out instead of a pop.
    return any(
        eff.type == "move_to" and eff.location_id == player.location_id
        for eff in event.effects
    )


def _redact_effect(player_id: str, effect):
    """Strip an effect of anything the snapshot would hide, keeping only what a
    witness in the room legitimately sees.

    Positional/spoken/narrative effects (move trails, speech, item movement,
    spawns, despawns, custom acts) are diegetically visible and pass through.
    But numeric magnitudes on *other* entities (an NPC's hp delta, coins moving
    between NPCs) and non-whitelisted prop writes are exactly what
    `project_scene` refuses to disclose — so they're dropped here too, keeping
    the event channel in lockstep with the snapshot. Returns the effect
    (possibly rewritten), or None to drop it.
    """
    t = effect.type
    if t in ("move_to", "speak", "custom", "transfer", "destroy"):
        return effect
    if t == "transfer_num":
        # The player's own transactions are theirs to see; between two NPCs the
        # amount is hidden (the snapshot never shows NPC coins).
        if effect.from_id == player_id or effect.to_id == player_id:
            return effect
        return None
    if t == "modify_num":
        # Own numbers (the player's hp bar) yes; another entity's, never.
        return effect if effect.entity_id == player_id else None
    if t == "set_prop":
        if effect.entity_id == player_id or effect.key in _VISIBLE_PROPS:
            return effect
        return None
    if t == "create_entity":
        ent = effect.entity
        if ent.id == player_id:
            return effect
        # A newcomer appears (position/name/kind visible), but its private props
        # (coins, hp, hidden flags) are redacted to the same whitelist as a
        # room entity in the snapshot.
        props = {k: ent.props[k] for k in _VISIBLE_PROPS if k in ent.props}
        meta = {k: ent.prop_meta[k] for k in props if k in ent.prop_meta}
        return effect.model_copy(
            update={"entity": ent.model_copy(update={"props": props, "prop_meta": meta})}
        )
    return effect  # the effect union is closed; unknown future types keep as-is


def project_event(world: WorldState, player_id: str, event: Event) -> Event | None:
    """A visibility-filtered copy of an event for the animation stream.

    Returns None when the event isn't visible or has nothing left to animate
    after redaction. The returned Event is a copy — the canonical logged event
    is never mutated.
    """
    if not event_visible(world, player_id, event):
        return None
    effects = [
        red for eff in event.effects if (red := _redact_effect(player_id, eff)) is not None
    ]
    if not effects:
        return None
    # An NPC actor's raw intent is its decision-model phrasing, which the text
    # player never sees; keep only the player's own.
    intent = event.intent if event.actor_id == player_id else ""
    return event.model_copy(update={"effects": effects, "intent": intent})
