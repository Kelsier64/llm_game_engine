"""Entities: every thing in the world (characters, items, props) is an Entity."""

from __future__ import annotations

from pydantic import BaseModel, Field

PropValue = str | int | float | bool

Tile = tuple[int, int]

# Well-known kinds; kind stays a free string so scenarios can invent new ones.
KIND_CHARACTER = "character"
KIND_ITEM = "item"
KIND_PROP = "prop"

# Reserved actor id for engine-originated events (genesis, director injections).
SYSTEM_ACTOR = "$system"


class Entity(BaseModel):
    """A single world object.

    Placement invariant (enforced by WorldState): an entity is either placed
    in a location (`location_id` + `tile`) or inside a container
    (`container_id`), never both.
    """

    id: str
    kind: str
    name: str
    description: str = ""
    tags: set[str] = Field(default_factory=set)
    props: dict[str, PropValue] = Field(default_factory=dict)
    # One-line meaning per prop key, for props whose name alone doesn't carry
    # it ("wet", "cursed"). Written by SetProp.description; read by views and
    # reviewers so emergent state stays interpretable long after the event
    # that created it scrolled out of context.
    prop_meta: dict[str, str] = Field(default_factory=dict)

    location_id: str | None = None
    tile: Tile | None = None
    container_id: str | None = None

    def is_placed(self) -> bool:
        return self.location_id is not None

    def is_contained(self) -> bool:
        return self.container_id is not None
