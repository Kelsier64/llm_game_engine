"""Scene-projection visibility tests.

These pin the structured projection to the same visibility rules as the text
view (resolve/view.py): private inventories, locked containers, a whitelisted
prop set, no NPC hp, and location-scoped event visibility.
"""

from datetime import datetime

from engine.core import Entity, Event, Speak, SpaceGraph, WorldState
from engine.core.effects import CreateEntity, ModifyNum, MoveTo, SetProp, TransferNum
from engine.io.web.projection import event_visible, project_event, project_scene
from engine.io.web.protocol import SnapshotMsg, server_to_json


def _world(space: SpaceGraph, start_time: datetime, entities: list[Entity]) -> WorldState:
    return WorldState.genesis(space, entities, start_time)


def _two_char_world(space: SpaceGraph, start_time: datetime) -> WorldState:
    return _world(
        space,
        start_time,
        [
            Entity(
                id="hero",
                kind="character",
                name="Hero",
                location_id="forest",
                tile=(1, 1),
                props={"hp": 10.0, "hp_max": 10.0},
            ),
            Entity(
                id="guard",
                kind="character",
                name="Guard",
                location_id="forest",
                tile=(3, 3),
                props={"hp": 6.0, "hp_max": 6.0, "coins": 20},
            ),
        ],
    )


def _event(start_time, effects, *, actor="guard", location="forest", intent=""):
    return Event(
        seq=0,
        game_time=start_time,
        actor_id=actor,
        effects=effects,
        intent=intent,
        location_id=location,
    )


def test_project_scene_basics(world: WorldState):
    scene = project_scene(world, "hero")

    assert scene.location.id == "forest"
    assert scene.player.tile == (1, 1)
    assert scene.player.props["hunger"] == 50  # the player sees their own props
    # The sword is visible in the room; the player is never in the entity list.
    ids = {e.id for e in scene.entities}
    assert "sword" in ids and "hero" not in ids
    assert scene.inventory == []
    # Geometry the renderer needs is present.
    assert (scene.location.width, scene.location.height) == (10, 10)
    assert (4, 0) in scene.location.blocked
    # The exit resolves its target's display name for the client.
    gate = next(e for e in scene.exits if e.name == "castle_gate")
    assert gate.to_location == "castle" and gate.to_name == "石堡"
    assert any(lm.name == "old_well" for lm in scene.landmarks)


def test_other_characters_inventory_is_opaque(space, start_time):
    world = _world(
        space,
        start_time,
        [
            Entity(id="hero", kind="character", name="Hero", location_id="forest", tile=(1, 1)),
            Entity(id="guard", kind="character", name="Guard", location_id="forest", tile=(3, 3)),
            Entity(id="dagger", kind="item", name="Dagger", container_id="guard"),
        ],
    )
    scene = project_scene(world, "hero")
    guard = next(e for e in scene.entities if e.id == "guard")
    # A character's pockets are private: opaque contents, never the held item.
    assert guard.contents is None
    assert all(e.id != "dagger" for e in scene.entities)


def test_locked_container_hides_contents_open_reveals(space, start_time):
    def build(locked: bool) -> WorldState:
        return _world(
            space,
            start_time,
            [
                Entity(id="hero", kind="character", name="Hero", location_id="forest", tile=(1, 1)),
                Entity(
                    id="crate",
                    kind="prop",
                    name="Crate",
                    location_id="forest",
                    tile=(5, 5),
                    props={"locked": locked},
                ),
                Entity(id="gem", kind="item", name="Gem", container_id="crate"),
            ],
        )

    locked_scene = project_scene(build(True), "hero")
    crate = next(e for e in locked_scene.entities if e.id == "crate")
    assert crate.contents is None  # opaque while locked

    open_scene = project_scene(build(False), "hero")
    crate = next(e for e in open_scene.entities if e.id == "crate")
    assert crate.contents is not None
    assert [c.id for c in crate.contents] == ["gem"]


def test_non_whitelisted_props_never_leak(space, start_time):
    world = _world(
        space,
        start_time,
        [
            Entity(id="hero", kind="character", name="Hero", location_id="forest", tile=(1, 1)),
            Entity(
                id="guard",
                kind="character",
                name="Guard",
                location_id="forest",
                tile=(3, 3),
                props={
                    "coins": 10,
                    "hp": 5,
                    "hp_max": 5,
                    "pronouns": "they/them",
                    "dead": False,
                },
            ),
        ],
    )
    scene = project_scene(world, "hero")
    guard = next(e for e in scene.entities if e.id == "guard")
    # Whitelisted status flags pass; hidden state (coins) and hp never do.
    assert guard.props.get("pronouns") == "they/them"
    assert "coins" not in guard.props
    assert "hp" not in guard.props and "hp_max" not in guard.props


def test_event_visibility_is_location_scoped(world: WorldState, start_time):
    def ev(location_id):
        return Event(
            seq=0,
            game_time=start_time,
            actor_id="hero",
            effects=[Speak(entity_id="hero", utterance="hi")],
            location_id=location_id,
        )

    assert event_visible(world, "hero", ev("forest")) is True  # hero is in forest
    assert event_visible(world, "hero", ev("castle")) is False  # elsewhere
    assert event_visible(world, "hero", ev(None)) is True  # global (weather/time)


def test_snapshot_message_round_trips(world: WorldState):
    scene = project_scene(world, "hero")
    message = SnapshotMsg(scene=scene)
    restored = SnapshotMsg.model_validate_json(server_to_json(message))
    assert restored == message


# --------------------------------------------- event-stream redaction (Finding 1)


def test_event_redaction_drops_other_entity_hp_delta(space, start_time):
    world = _two_char_world(space, start_time)
    # An NPC's hp change must never reach the wire — the only effect, so the
    # whole event drops.
    ev = _event(start_time, [ModifyNum(entity_id="guard", key="hp", delta=-3)])
    assert project_event(world, "hero", ev) is None


def test_event_redaction_keeps_players_own_hp_delta(space, start_time):
    world = _two_char_world(space, start_time)
    ev = _event(
        start_time, [ModifyNum(entity_id="hero", key="hp", delta=-3)], actor="hero"
    )
    proj = project_event(world, "hero", ev)
    assert proj is not None and proj.effects[0].type == "modify_num"


def test_event_redaction_drops_npc_to_npc_currency(space, start_time):
    world = _two_char_world(space, start_time)
    ev = _event(
        start_time, [TransferNum(from_id="guard", to_id="tobb", key="coins", amount=5)]
    )
    assert project_event(world, "hero", ev) is None


def test_event_redaction_keeps_currency_involving_player(space, start_time):
    world = _two_char_world(space, start_time)
    ev = _event(
        start_time,
        [TransferNum(from_id="hero", to_id="guard", key="coins", amount=5)],
        actor="hero",
    )
    proj = project_event(world, "hero", ev)
    assert proj is not None and proj.effects[0].type == "transfer_num"


def test_event_redaction_filters_setprop_by_whitelist(space, start_time):
    world = _two_char_world(space, start_time)
    hidden = _event(start_time, [SetProp(entity_id="guard", key="hidden", value=True)])
    assert project_event(world, "hero", hidden) is None  # non-whitelisted → dropped
    flag = _event(start_time, [SetProp(entity_id="guard", key="dead", value=True)])
    assert project_event(world, "hero", flag) is not None  # status flag → kept


def test_event_redaction_clears_npc_intent_keeps_speech(space, start_time):
    world = _two_char_world(space, start_time)
    ev = _event(
        start_time,
        [Speak(entity_id="guard", utterance="Halt!")],
        intent="npc plan: intimidate the traveler",
    )
    proj = project_event(world, "hero", ev)
    assert proj is not None
    assert proj.intent == ""  # NPC decision phrasing never streams
    assert proj.effects[0].type == "speak" and proj.effects[0].utterance == "Halt!"


def test_event_redaction_keeps_movement_and_hides_other_locations(space, start_time):
    world = _two_char_world(space, start_time)
    moved = _event(
        start_time, [MoveTo(entity_id="guard", location_id="forest", tile=(4, 3))]
    )
    proj = project_event(world, "hero", moved)
    assert proj is not None and proj.effects[0].type == "move_to"

    elsewhere = _event(
        start_time, [Speak(entity_id="guard", utterance="hi")], location="castle"
    )
    assert project_event(world, "hero", elsewhere) is None


def test_event_visible_to_departure_source_room(space, start_time):
    world = _two_char_world(space, start_time)  # hero + guard both in forest
    # Guard walks forest → castle; the event is scoped to the destination
    # (castle), but a source-room step keeps it visible to the hero left behind,
    # so the walk-out animates instead of the guard popping away.
    depart = _event(
        start_time,
        [
            MoveTo(entity_id="guard", location_id="forest", tile=(9, 5)),
            MoveTo(entity_id="guard", location_id="castle", tile=(0, 5)),
        ],
        location="castle",
    )
    proj = project_event(world, "hero", depart)
    assert proj is not None
    assert [e.type for e in proj.effects] == ["move_to", "move_to"]


def test_event_hidden_when_move_is_wholly_elsewhere(space, start_time):
    world = _two_char_world(space, start_time)
    away = _event(
        start_time,
        [MoveTo(entity_id="guard", location_id="castle", tile=(3, 3))],
        location="castle",
    )
    assert project_event(world, "hero", away) is None


def test_event_redaction_scrubs_created_entity_private_props(space, start_time):
    world = _two_char_world(space, start_time)
    thug = Entity(
        id="thug",
        kind="character",
        name="Thug",
        location_id="forest",
        tile=(5, 5),
        props={"hp": 8.0, "coins": 30, "pronouns": "he/him"},
    )
    ev = _event(start_time, [CreateEntity(entity=thug)])
    proj = project_event(world, "hero", ev)
    assert proj is not None
    created = proj.effects[0].entity
    assert "hp" not in created.props and "coins" not in created.props
    assert created.props.get("pronouns") == "he/him"  # whitelisted passes
    assert created.name == "Thug" and created.tile == (5, 5)  # appearance intact
