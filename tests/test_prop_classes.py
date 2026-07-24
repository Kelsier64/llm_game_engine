"""Unit tests for the prop-class table (core, no LLM)."""

from datetime import datetime

from engine.core import Entity, PropClasses, WorldState
from engine.core.space import Location, SpaceGraph


def test_defaults_cover_the_built_in_classes():
    pc = PropClasses.defaults()
    assert pc.is_currency("coins") and pc.is_currency("gems")
    assert pc.is_terminal("dead")
    assert pc.is_restraint("bound") and pc.is_restraint("immobilized")
    assert pc.is_capped("hp")
    assert not pc.is_currency("hp")
    assert not pc.is_capped("hunger")


def test_extend_is_additive_and_keeps_defaults():
    pc = PropClasses.defaults().extend(
        currency=["shards"], restraint=["webbed"], capped={"sanity": "sanity_max"}
    )
    assert pc.is_currency("shards")  # added
    assert pc.is_currency("coins")   # default kept
    assert pc.is_restraint("webbed") and pc.is_restraint("bound")
    assert pc.is_capped("sanity") and pc.is_capped("hp")


def test_extend_accepts_a_lone_string_without_splitting_it():
    # A scenario that wrote `currency: shards` instead of `[shards]` must not
    # become the set {'s','h','a','r','d','s'}.
    pc = PropClasses.defaults().extend(currency="shards")
    assert pc.is_currency("shards")
    assert not pc.is_currency("s")


def test_extend_capped_cannot_remap_an_engine_default():
    # Additive only: a scenario may add a new vital stat but must NOT be able to
    # repoint the built-in hp cap at some other prop (which would let the
    # magnitude guard read the wrong ceiling). extend() ignores the remap.
    pc = PropClasses.defaults().extend(capped={"hp": "hunger", "sanity": "sanity_max"})
    assert pc.capped["hp"] == "hp_max"      # engine default preserved
    assert pc.capped["sanity"] == "sanity_max"  # new stat added


def test_extend_tolerates_none_declarations():
    # An empty YAML sub-key parses to None; it is an empty declaration, not a
    # crash (frozenset(None) would raise).
    pc = PropClasses.defaults().extend(currency=None, restraint=None, capped=None)
    assert pc.is_currency("coins")  # defaults intact, no exception


def _char(**props) -> Entity:
    return Entity(id="x", kind="character", name="X", props=props)


def test_cap_reference_prefers_the_max_prop():
    pc = PropClasses.defaults()
    # A wounded target: cap is the full bar (hp_max), not the current hp.
    assert pc.cap_reference(_char(hp=3, hp_max=35), "hp") == 35.0


def test_cap_reference_falls_back_to_current_value():
    pc = PropClasses.defaults()
    assert pc.cap_reference(_char(hp=10), "hp") == 10.0


def test_cap_reference_none_when_unusable():
    pc = PropClasses.defaults()
    assert pc.cap_reference(_char(), "hp") is None            # prop absent
    assert pc.cap_reference(_char(hp=0), "hp") is None        # non-positive
    assert pc.cap_reference(_char(hp=True), "hp") is None     # bool, not a number
    assert pc.cap_reference(_char(hunger=50), "hunger") is None  # not a capped key


def test_world_carries_and_fork_preserves_prop_classes():
    space = SpaceGraph(
        locations={"room": Location(id="room", name="Room", width=4, height=4)}
    )
    pc = PropClasses.defaults().extend(currency=["shards"])
    world = WorldState.genesis(space, [], datetime(1200, 1, 1, 12, 0), pc)
    assert world.prop_classes.is_currency("shards")
    # A fork must keep the scenario's declarations, or dry-run guards would use
    # engine defaults and miss a scenario-declared currency mid-plan.
    assert world.fork().prop_classes.is_currency("shards")
