"""Two-layer spatial model.

Semantic layer (what the LLM reasons about): named locations, exits between
them, and named landmarks inside each location.

Geometric layer (what the engine and future 2D renderer use): each location
carries a tile grid; entities and landmarks have tile coordinates.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from engine.core.entity import Tile


class Landmark(BaseModel):
    """A named anchor inside a location ("fireplace", "bar counter")."""

    name: str
    description: str = ""
    anchor: Tile


class Exit(BaseModel):
    """A one-way connection to another location.

    Two-way passages are two Exit objects, one per side.
    """

    name: str
    to_location: str
    position: Tile  # tile in this location where the exit sits
    arrival: Tile  # tile the traveller appears at in the target location


class Location(BaseModel):
    id: str
    name: str
    description: str = ""
    width: int
    height: int
    blocked: set[Tile] = Field(default_factory=set)
    landmarks: dict[str, Landmark] = Field(default_factory=dict)
    exits: dict[str, Exit] = Field(default_factory=dict)

    def in_bounds(self, tile: Tile) -> bool:
        x, y = tile
        return 0 <= x < self.width and 0 <= y < self.height

    def walkable(self, tile: Tile) -> bool:
        return self.in_bounds(tile) and tile not in self.blocked


class SpaceGraph(BaseModel):
    """All locations in the world. Static configuration, not part of the event log."""

    locations: dict[str, Location] = Field(default_factory=dict)

    def location(self, location_id: str) -> Location:
        loc = self.locations.get(location_id)
        if loc is None:
            raise KeyError(f"unknown location: {location_id}")
        return loc

    def has(self, location_id: str) -> bool:
        return location_id in self.locations
