"""The guard registry: the deterministic defense line, one rule per function.

Every guard inspects a single effect in the context of the acting character
and either passes, rejects with a reason, rewrites the effect, flags the
step for plausibility review, or settles it (deterministically legitimate —
no further guards or review needed). `expand.py` runs the registry for each
effect before its purely mechanical movement expansion.

Adding a defence = writing one function under a `@guard(...)` decorator —
never growing a match statement. Guards run in registration order and the
first rejection wins, so keep cheap existence/presence checks registered
before rules that assume the target exists.

Prompt rules (`llm/prompts.py`) only lower the frequency of bad proposals;
anything that must *hold* belongs here (project invariant #3).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from engine.core.effects import Effect
from engine.core.entity import KIND_CHARACTER, Entity
from engine.core.prop_classes import LOCKED_KEY
from engine.core.world import WorldState

# An utterance that is nothing but a bracketed stage direction, e.g.
# "(nods at Aragorn)" or "*waves*" — an action smuggled into speech. Keeps
# the CJK bracket forms too, since models occasionally emit them regardless
# of the game language.
_STAGE_DIRECTION = re.compile(r"^([（(【\[].*[）)】\]]|\*.*\*)$", re.DOTALL)

# The rule-relevant meaning of prop keys (which are currency / terminal /
# restraint / capped) is world config, not a module constant: guards read it
# off `ctx.world.prop_classes` so a scenario's declarations reach every
# defence. See engine.core.prop_classes.


@dataclass
class GuardContext:
    world: WorldState
    actor: Entity
    location_id: str  # where the actor stands as the step has progressed


@dataclass
class GuardVerdict:
    problem: str | None = None  # reject the effect with this reason
    replace: Effect | None = None  # continue with this rewritten effect
    review: str | None = None  # flag the step for plausibility review
    settled: bool = False  # deterministically legitimate; skip later guards


Guard = Callable[[GuardContext, Effect], GuardVerdict | None]

_REGISTRY: dict[str, list[Guard]] = {}


def guard(*effect_types: str) -> Callable[[Guard], Guard]:
    def register(fn: Guard) -> Guard:
        for effect_type in effect_types:
            _REGISTRY.setdefault(effect_type, []).append(fn)
        return fn

    return register


def run_guards(
    ctx: GuardContext, effect: Effect
) -> tuple[Effect | None, str | None, list[str]]:
    """Run every registered guard for this effect's type, in order.

    Returns (effect, problem, review_reasons): the effect is None when a
    guard rejected it, possibly rewritten otherwise.
    """
    reviews: list[str] = []
    for fn in _REGISTRY.get(effect.type, []):
        verdict = fn(ctx, effect)
        if verdict is None:
            continue
        if verdict.problem:
            return None, verdict.problem, reviews
        if verdict.replace is not None:
            effect = verdict.replace
        if verdict.review:
            reviews.append(verdict.review)
        if verdict.settled:
            break
    return effect, None, reviews


def _position_of(world: WorldState, entity_id: str):
    try:
        return world.resolved_position(entity_id)
    except KeyError:
        return None


def _held_by(world: WorldState, entity_id: str, holder_id: str) -> bool:
    """Whether entity_id sits (transitively) inside holder_id's inventory."""
    seen: set[str] = set()
    cursor = world.entities.get(entity_id)
    while cursor is not None and cursor.container_id is not None:
        if cursor.container_id == holder_id:
            return True
        if cursor.id in seen:
            return False
        seen.add(cursor.id)
        cursor = world.entities.get(cursor.container_id)
    return False


# --------------------------------------------------------------- the guards


@guard("move_to", "transfer", "transfer_num")
def actor_not_restrained(ctx: GuardContext, effect: Effect) -> GuardVerdict | None:
    # A restrained character (tied up, pinned) keeps their voice but loses
    # their legs and hands: no walking, no taking/giving/dropping — a
    # deterministic backstop so "bound" survives beyond the narration that
    # created it. Freeing = set_prop immobilized/bound false (by the captor,
    # a helper, or a plausibility-reviewed struggle).
    if not ctx.world.prop_classes.is_restrained(ctx.actor):
        return None
    if effect.type == "move_to" and effect.entity_id != ctx.actor.id:
        return None
    return GuardVerdict(
        problem=f"{ctx.actor.name} is bound and cannot walk or handle items; "
        "getting free comes first"
    )


@guard("speak")
def speak_own_voice_only(ctx: GuardContext, effect: Effect) -> GuardVerdict | None:
    # Nobody speaks with another's voice: an actor's plan can only put words
    # in the actor's own mouth. Without this, an NPC's step could commit a
    # speak under the *player's* entity_id and the room would perceive it as
    # the player talking (real playtest finding).
    if effect.entity_id == ctx.actor.id:
        return None
    speaker = ctx.world.entities.get(effect.entity_id)
    name = speaker.name if speaker else effect.entity_id
    return GuardVerdict(
        problem=f"only {ctx.actor.name} speaks on their own turn; you "
        f"cannot script {name}'s words — if you expect a "
        "reply, end the step and let them answer themselves"
    )


@guard("speak")
def speak_words_only(ctx: GuardContext, effect: Effect) -> GuardVerdict | None:
    utterance = effect.utterance.strip()
    if utterance and not _STAGE_DIRECTION.fullmatch(utterance):
        return None
    return GuardVerdict(
        problem=f'speak is only for words said aloud; "{effect.utterance}" '
        "is an action or stage direction — put it in the "
        "summary_note instead, and don't propose speak when "
        "nothing is spoken"
    )


@guard("speak")
def speak_target_reachable(ctx: GuardContext, effect: Effect) -> GuardVerdict | None:
    if effect.target_id is None or effect.target_id == ctx.actor.id:
        return None
    # A dangling target_id would poison the canonical log. If the addressee
    # isn't a real entity, keep the words but drop the target (talking to
    # the air, e.g. calling for an absent king).
    if effect.target_id not in ctx.world.entities:
        return GuardVerdict(replace=effect.model_copy(update={"target_id": None}))
    # A real entity that isn't here can't be spoken to — the speaker (often
    # the player) may not have noticed they left.
    target = ctx.world.get(effect.target_id)
    tpos = _position_of(ctx.world, effect.target_id)
    if tpos is None or tpos[0] != ctx.location_id:
        return GuardVerdict(
            problem=f"{target.name} ({effect.target_id}) is not here "
            "and cannot hear these words; if the character "
            "still wants to speak (to themselves or calling "
            "out), use speak without a target_id and state "
            "clearly in the summary_note that the person is "
            "absent"
        )
    if ctx.world.prop_classes.is_dead(target):
        return GuardVerdict(
            problem=f"{target.name} is dead and will never respond; "
            "if the character still wants to speak to the "
            "corpse or to themselves, use speak without a "
            "target_id and state clearly in the summary_note "
            "that the person is dead"
        )
    return None


@guard("custom")
def custom_reaches_only_present(
    ctx: GuardContext, effect: Effect
) -> GuardVerdict | None:
    # A custom act can only reach entities that are actually here. Naming an
    # absent character (e.g. shoving a barkeep who stayed in the tavern)
    # would let the log assert an interaction that never happened — the same
    # failure the speak guard prevents.
    absent = next(
        (
            ctx.world.get(eid).name
            for eid in effect.entity_ids
            if eid != ctx.actor.id
            and eid in ctx.world.entities
            and ctx.world.get(eid).kind == KIND_CHARACTER
            and (
                (p := _position_of(ctx.world, eid)) is None
                or p[0] != ctx.location_id
            )
        ),
        None,
    )
    if absent is None:
        return None
    return GuardVerdict(
        problem=f"{absent} is not here, so this act cannot reach "
        "them; a custom effect can only involve entities "
        "that are present"
    )


@guard("transfer")
def transfer_entity_exists(ctx: GuardContext, effect: Effect) -> GuardVerdict | None:
    if effect.to_container_id is None:
        return None  # ground drop; commit validation reports unknowns
    if effect.entity_id in ctx.world.entities:
        return None
    return GuardVerdict(problem=f"unknown entity: {effect.entity_id}")


@guard("transfer")
def taking_needs_consent_or_an_open_lid(
    ctx: GuardContext, effect: Effect
) -> GuardVerdict | None:
    # Taking an item held by another *living* person needs their consent (a
    # role interaction). Taking from an inanimate container (drawer, chest)
    # — or searching a corpse — is fine — you just reach in.
    if effect.to_container_id != ctx.actor.id:
        return None
    entity = ctx.world.get(effect.entity_id)
    if entity.container_id in (None, ctx.actor.id):
        return None
    holder = ctx.world.get(entity.container_id)
    if holder.kind == KIND_CHARACTER and not ctx.world.prop_classes.is_dead(holder):
        return GuardVerdict(
            problem=f"{entity.name} is held by {holder.name} and cannot simply be taken; "
            "interact with them instead"
        )
    if ctx.world.prop_classes.is_locked(holder):
        return GuardVerdict(
            problem=f"{holder.name} is locked; unlock it first to take out {entity.name}"
        )
    return None


@guard("set_prop", "modify_num", "destroy")
def change_reaches_only_present(
    ctx: GuardContext, effect: Effect
) -> GuardVerdict | None:
    # State changes have the same reach rule as custom acts: you can't
    # unlock a strongbox from another room or wound someone who left. An
    # entity held by someone present resolves to their position, so
    # "unlock the chest in front of you" still passes.
    eid = effect.entity_id
    if eid == ctx.actor.id or eid not in ctx.world.entities:
        return None  # unknown ids are commit validation's report to make
    pos = _position_of(ctx.world, eid)
    if pos is not None and pos[0] == ctx.location_id:
        return None
    return GuardVerdict(
        problem=f"{ctx.world.get(eid).name} is not at your location, so this "
        "change cannot reach it; go there first"
    )


@guard("set_prop")
def death_is_not_declared(ctx: GuardContext, effect: Effect) -> GuardVerdict | None:
    # G1's worst hole: set_prop(other, dead, true) used to commit with zero
    # review — instant kill by declaration. Death only ever comes from the
    # engine's casualty rule; revival is at least reviewed.
    if not ctx.world.prop_classes.is_terminal(effect.key):
        return None
    target = ctx.world.entities.get(effect.entity_id)
    if target is None or target.kind != KIND_CHARACTER:
        return None
    if bool(effect.value):
        return GuardVerdict(
            problem=f"nobody declares {target.name} dead: death is the "
            "engine's call when wounds bring hp to 0 — propose the act "
            "and its modify_num toll instead"
        )
    return GuardVerdict(
        review=f"reviving {target.name} by clearing '{effect.key}'",
        settled=True,
    )


@guard("set_prop")
def unlocking_needs_the_key(ctx: GuardContext, effect: Effect) -> GuardVerdict | None:
    # "Must hold the matching key" was prompt-only (and live playtests
    # opened locked strongboxes by persuasion). Convention: the container's
    # `key_id` prop names its key entity — holding that key settles the
    # unlock deterministically; a lock with no known key goes to review.
    if effect.key != LOCKED_KEY or bool(effect.value):
        return None
    target = ctx.world.entities.get(effect.entity_id)
    if target is None or not ctx.world.prop_classes.is_locked(target):
        return None  # unknown or already unlocked; nothing to defend
    key_id = ctx.world.prop_classes.lock_key_id(target)
    if key_id is None or key_id not in ctx.world.entities:
        return GuardVerdict(
            review=f"unlocking {target.name}, which names no key — does the "
            "actor have a real means to open it?",
            settled=True,
        )
    if _held_by(ctx.world, key_id, ctx.actor.id):
        return GuardVerdict(settled=True)
    key = ctx.world.get(key_id)
    return GuardVerdict(
        problem=f"{target.name} is locked and {ctx.actor.name} does not hold "
        f"{key.name}; get the key first, or propose forcing it open as an "
        "explicit attempt"
    )


@guard("set_prop")
def restraint_goes_to_the_referee(
    ctx: GuardContext, effect: Effect
) -> GuardVerdict | None:
    # Restraining someone is the contest layer's case, not review's: the
    # pipeline sends it to the referee (or lets it land on the helpless).
    if (
        effect.entity_id != ctx.actor.id
        and ctx.world.prop_classes.is_restraint(effect.key)
        and bool(effect.value)
        and (target := ctx.world.entities.get(effect.entity_id)) is not None
        and target.kind == KIND_CHARACTER
    ):
        return GuardVerdict(settled=True)
    return None


@guard("set_prop")
def touching_others_state_is_reviewed(
    ctx: GuardContext, effect: Effect
) -> GuardVerdict | None:
    if effect.entity_id == ctx.actor.id:
        return None
    target = ctx.world.entities.get(effect.entity_id)
    if target is None:
        return None
    return GuardVerdict(
        review=f"setting {target.name}'s '{effect.key}' to {effect.value!r}"
    )


@guard("modify_num")
def wealth_needs_a_source(ctx: GuardContext, effect: Effect) -> GuardVerdict | None:
    # Conservation, structurally: currency never increases in place. Live
    # playtest minted 200 coins this way; transfer_num makes the exploit
    # inexpressible rather than merely reviewable.
    if effect.delta <= 0 or not ctx.world.prop_classes.is_currency(effect.key):
        return None
    return GuardVerdict(
        problem=f"{effect.key} cannot increase out of nowhere: move money "
        f"with transfer_num(from_id=<payer>, to_id=<receiver>, "
        f"key='{effect.key}', amount=...), which debits whoever pays in the "
        "same effect"
    )


@guard("modify_num")
def hostile_magnitude_is_capped(
    ctx: GuardContext, effect: Effect
) -> GuardVerdict | None:
    # A single hostile change to a vital stat can't overshoot a full bar of it.
    # Live playtest: "an unavoidable killing blow, -999 hp" landed in full on a
    # 35-hp target — the proposer, not the world, dictating the magnitude. The
    # cap is deterministic and runs BEFORE the contest layer, so it protects
    # both the living (whose capped toll the referee then scales) and the
    # helpless (who skip the referee and would otherwise eat the raw number).
    # It is a floor on sanity, not a balance knob: how hard a blow lands is the
    # referee's call within this ceiling.
    if effect.delta >= 0 or effect.entity_id == ctx.actor.id:
        return None
    target = ctx.world.entities.get(effect.entity_id)
    if target is None or target.kind != KIND_CHARACTER:
        return None
    if not ctx.world.prop_classes.is_capped(effect.key):
        return None
    ref = ctx.world.prop_classes.cap_reference(target, effect.key)
    if ref is None or abs(effect.delta) <= ref:
        return None
    return GuardVerdict(
        problem=f"a single blow cannot take more than {target.name}'s {effect.key} "
        f"ceiling ({ref:g}); you proposed {effect.delta:g}. State the attempt "
        "with a sensible toll and let the referee decide how hard it lands — "
        "never dictate an overwhelming number"
    )


@guard("modify_num")
def touching_others_numbers_is_reviewed(
    ctx: GuardContext, effect: Effect
) -> GuardVerdict | None:
    if effect.entity_id == ctx.actor.id:
        return None
    target = ctx.world.entities.get(effect.entity_id)
    if target is None:
        return None
    if target.kind == KIND_CHARACTER and effect.delta < 0:
        # Hostile tolls are the contest layer's case: present, living,
        # unrestrained targets get the referee; the helpless simply take it
        # (accepted design — coup de grâce, corpse handling).
        return GuardVerdict(settled=True)
    return GuardVerdict(
        review=f"changing {target.name}'s {effect.key} by {effect.delta:+g}"
    )


@guard("transfer_num")
def transfer_num_reaches_only_present(
    ctx: GuardContext, effect: Effect
) -> GuardVerdict | None:
    for eid in (effect.from_id, effect.to_id):
        if eid == ctx.actor.id or eid not in ctx.world.entities:
            continue  # unknown ids are commit validation's report to make
        pos = _position_of(ctx.world, eid)
        if pos is None or pos[0] != ctx.location_id:
            return GuardVerdict(
                problem=f"{ctx.world.get(eid).name} is not at your location, "
                "so nothing can change hands with it; go there first"
            )
    return None


@guard("transfer_num")
def taking_money_needs_consent_or_an_open_lid(
    ctx: GuardContext, effect: Effect
) -> GuardVerdict | None:
    # Same consent rule as taking items: a living person's purse is theirs;
    # a corpse or an unlocked container is a reach-in.
    source = ctx.world.entities.get(effect.from_id)
    if source is None or effect.from_id == ctx.actor.id:
        return None
    if source.kind == KIND_CHARACTER and not ctx.world.prop_classes.is_dead(source):
        return GuardVerdict(
            problem=f"{source.name}'s {effect.key} cannot simply be taken; "
            "interact with them instead"
        )
    if ctx.world.prop_classes.is_locked(source):
        return GuardVerdict(
            problem=f"{source.name} is locked; unlock it first to take "
            f"out its {effect.key}"
        )
    return None


@guard("destroy")
def destruction_has_limits(ctx: GuardContext, effect: Effect) -> GuardVerdict | None:
    target = ctx.world.entities.get(effect.entity_id)
    if target is None:
        return None  # commit validation reports unknowns
    if target.kind == KIND_CHARACTER:
        return GuardVerdict(
            problem=f"{target.name} is a character, not an object to erase: "
            "characters fall through wounds (modify_num hp) and the "
            "engine's death rule, and corpses stay in the world"
        )
    # Every destroy is reviewed, including your own possessions. "You hold it,
    # so it's yours to consume" was the wrong question: it asks whether the
    # actor *may* destroy this thing, never whether this thing is what the
    # intent was about. A live playtest turned "drink from my mug of ale" into
    # destroy(purse) with a note about the ale — held, permitted, and a lie.
    # The review is the only layer that sees the intent, the note and the
    # effects together, and destroys are rare enough that always paying for it
    # costs little.
    if effect.entity_id == ctx.actor.id or _held_by(
        ctx.world, effect.entity_id, ctx.actor.id
    ):
        return GuardVerdict(
            review=f"destroying {target.name}, which {ctx.actor.name} holds — is "
            "this the thing the intent names, and does the intent really "
            "consume or break it?"
        )
    return GuardVerdict(
        review=f"destroying {target.name}, which {ctx.actor.name} is not holding"
    )


@guard("create_entity")
def creation_is_reviewed(ctx: GuardContext, effect: Effect) -> GuardVerdict | None:
    # create_entity used to commit with zero review — conjuring from thin
    # air. Legitimate creation (cooking, crafting, writing a note) passes
    # review because the ingredients and act are visible in the context.
    return GuardVerdict(
        review=f"creating a new entity ({effect.entity.name}) — what present "
        "materials or act does it come from?"
    )


# --------------------------------------------------- cross-effect (batch) rule


def magnitude_batch_problem(
    world: WorldState, actor_id: str, effects: list[Effect]
) -> str | None:
    """Cross-effect magnitude ceiling: the per-effect `hostile_magnitude_is_capped`
    guard can't see siblings, so two -20 modify_num on one 35-hp target would
    each pass while summing to -40. This aggregates every negative modify_num on
    the same (target, capped prop) within a step and rejects when the combined
    toll overshoots the ceiling — the referee only ever scales a sane proposal
    down, never up, so a raw combined toll past a full bar is always too much.
    Runs in the resolve layer (never in core replay); the first offender wins.
    """
    totals: dict[tuple[str, str], float] = {}
    for e in effects:
        if (
            e.type == "modify_num"
            and e.delta < 0
            and e.entity_id != actor_id
            and world.prop_classes.is_capped(e.key)
        ):
            key = (e.entity_id, e.key)
            totals[key] = totals.get(key, 0.0) + e.delta
    for (entity_id, prop_key), total in totals.items():
        target = world.entities.get(entity_id)
        if target is None or target.kind != KIND_CHARACTER:
            continue
        ref = world.prop_classes.cap_reference(target, prop_key)
        if ref is not None and abs(total) > ref:
            return (
                f"the combined change to {target.name}'s {prop_key} in one step "
                f"is {total:g}, past its ceiling ({ref:g}); a single step cannot "
                "take more than a full bar — split it across turns or lower the "
                "toll and let the referee decide how hard it lands"
            )
    return None
