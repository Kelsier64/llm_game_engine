"""The effect algebra: the closed set of state changes the world accepts.

LLMs never mutate state directly — they propose lists of these effects.
`Custom` is the escape hatch for actions the algebra can't express; it only
carries narrative and prop-level meaning and must pass a plausibility review
in the validator before being committed.
"""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field

from engine.core.entity import Entity, PropValue, Tile


class MoveTo(BaseModel):
    """Place an entity at a tile in a location (single step of a path, or an
    exit transition — the resolver expands long moves into sequences)."""

    type: Literal["move_to"] = "move_to"
    entity_id: str
    location_id: str
    tile: Tile


class Transfer(BaseModel):
    """Move an entity into a container (pick up, give, stash) or drop it to
    the ground (`to_container_id=None`, requires location/tile)."""

    type: Literal["transfer"] = "transfer"
    entity_id: str
    to_container_id: str | None = None
    location_id: str | None = None
    tile: Tile | None = None


class SetProp(BaseModel):
    """Set one prop. For a novel condition whose key alone doesn't carry its
    meaning ("wet", "cursed"), `description` records what it means — stored
    on the entity's prop_meta so later turns can still interpret it."""

    type: Literal["set_prop"] = "set_prop"
    entity_id: str
    key: str
    value: PropValue
    description: str | None = None


class ModifyNum(BaseModel):
    """Additive change to a numeric prop, with optional clamping.

    Missing props start at 0.
    """

    type: Literal["modify_num"] = "modify_num"
    entity_id: str
    key: str
    delta: float
    minimum: float | None = None
    maximum: float | None = None


class TransferNum(BaseModel):
    """Move `amount` of a numeric prop (coins, arrows, rations) between two
    entities atomically: the source loses exactly what the target gains, so
    the total is conserved by construction — payment, loot and trade can't
    create value out of nothing.
    """

    type: Literal["transfer_num"] = "transfer_num"
    from_id: str
    to_id: str
    key: str
    amount: float = Field(gt=0)


class CreateEntity(BaseModel):
    type: Literal["create_entity"] = "create_entity"
    entity: Entity


class Destroy(BaseModel):
    type: Literal["destroy"] = "destroy"
    entity_id: str


class Speak(BaseModel):
    """An utterance. Pure event — changes no state, but observers hear it."""

    type: Literal["speak"] = "speak"
    entity_id: str
    utterance: str
    target_id: str | None = None


class Custom(BaseModel):
    """Escape-hatch effect: freeform outcome the algebra can't express.

    Changes no structured state by itself; pair it with SetProp/etc. for any
    mechanical consequences. The validator sends these to a small model for a
    plausibility check before committing.
    """

    type: Literal["custom"] = "custom"
    description: str
    entity_ids: list[str] = Field(default_factory=list)


Effect = Annotated[
    Union[
        MoveTo,
        Transfer,
        SetProp,
        ModifyNum,
        TransferNum,
        CreateEntity,
        Destroy,
        Speak,
        Custom,
    ],
    Field(discriminator="type"),
]
