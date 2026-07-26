"""The text view and the structured projection must answer visibility the same.

Before `resolve/visibility.py` these rules were written twice — once for the
LLM's prose, once for the browser's scene — and had already drifted: the flag
renderers keyed off the literal props "immobilized"/"bound" while the guards
read `world.prop_classes.restraint`, so a scenario declaring its own restraint
got the condition enforced but shown nowhere. These tests pin the two surfaces
to one source.
"""

from datetime import datetime

from engine.core import Entity, Location, SpaceGraph, WorldState
from engine.core.prop_classes import PropClasses
from engine.io.web.projection import project_scene
from engine.resolve.view import render_actor_view
from engine.resolve.visibility import (
    reveals_contents,
    status_flags,
    visible_entities,
    visible_props,
)

START = datetime(1200, 5, 1, 8, 0)


def _world(prop_classes: PropClasses | None = None) -> WorldState:
    space = SpaceGraph(
        locations={"r": Location(id="r", name="Room", width=6, height=6)}
    )
    entities = [
        Entity(
            id="hero", kind="character", name="Hero", location_id="r", tile=(1, 1),
            props={"hp": 20.0, "hp_max": 20.0, "coins": 7},
        ),
        Entity(
            id="guard", kind="character", name="Guard", location_id="r", tile=(2, 2),
            props={"hp": 9.0, "coins": 40, "pronouns": "she/her", "petrified": True},
        ),
        Entity(
            id="pouch", kind="item", name="Pouch", container_id="guard"
        ),
        Entity(
            id="drawer", kind="prop", name="Drawer", location_id="r", tile=(3, 3)
        ),
        Entity(id="note", kind="item", name="Note", container_id="drawer"),
        Entity(
            id="safe", kind="prop", name="Safe", location_id="r", tile=(4, 4),
            props={"locked": True, "key_id": "brass_key"},
        ),
        Entity(id="deed", kind="item", name="Deed", container_id="safe"),
    ]
    return WorldState.genesis(space, entities, START, prop_classes)


def _restraint_world() -> WorldState:
    """A world whose scenario declares `petrified` as a restraint condition."""
    return _world(PropClasses.defaults().extend(restraint=["petrified"]))


# ------------------------------------------------------------ the rules alone


def test_visible_entities_excludes_the_actor():
    world = _world()
    ids = {e.id for e in visible_entities(world, "hero")}
    assert ids == {"guard", "drawer", "safe"}  # contained items are not "at" a location


def test_contents_are_revealed_only_for_open_non_characters():
    world = _world()
    assert reveals_contents(world, world.get("drawer"))
    assert not reveals_contents(world, world.get("safe"))  # locked
    assert not reveals_contents(world, world.get("guard"))  # pockets are private


def test_visible_props_hide_hp_and_money():
    world = _world()
    props = visible_props(world, world.get("guard"))
    assert props == {"pronouns": "she/her"}  # petrified is not a class here
    assert "hp" not in props and "coins" not in props


def test_declared_restraint_becomes_visible():
    world = _restraint_world()
    assert "petrified" in world.prop_classes.visible
    assert visible_props(world, world.get("guard"))["petrified"] is True
    assert "petrified" in status_flags(world, world.get("guard"))


def test_sprite_is_data_for_the_renderer_not_prose():
    world = _world()
    world.get("guard").props["sprite"] = "guard_a"
    assert visible_props(world, world.get("guard"))["sprite"] == "guard_a"
    assert "guard_a" not in status_flags(world, world.get("guard"))


# --------------------------------------------------- both surfaces, one answer


def test_text_and_scene_agree_on_a_declared_restraint():
    world = _restraint_world()
    view = render_actor_view(world, "hero")
    scene = project_scene(world, "hero")
    guard = next(e for e in scene.entities if e.id == "guard")

    assert "petrified" in view
    assert guard.props.get("petrified") is True


def test_text_and_scene_agree_on_containers():
    world = _world()
    view = render_actor_view(world, "hero")
    scene = project_scene(world, "hero")
    by_id = {e.id: e for e in scene.entities}

    # open drawer: both show what's inside
    assert "contains Note" in view
    assert [c.name for c in by_id["drawer"].contents or []] == ["Note"]
    # locked safe: neither does
    assert "Deed" not in view
    assert by_id["safe"].contents is None
    # a character's pocket: neither does
    assert "Pouch" not in view
    assert by_id["guard"].contents is None


def test_neither_surface_leaks_another_character_s_numbers():
    world = _world()
    view = render_actor_view(world, "hero")
    scene = project_scene(world, "hero")
    guard = next(e for e in scene.entities if e.id == "guard")

    assert "40" not in view  # the guard's purse
    assert "coins" not in guard.props and "hp" not in guard.props
    # the player's own numbers stay fully visible to the player
    assert scene.player.props["coins"] == 7
    assert "coins=7" in view
