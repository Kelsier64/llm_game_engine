"""Declarative semantics of prop *keys*, shared by every guard.

What a prop key *means* to the rules — is it money that must be conserved, a
terminal fact nobody may declare, a restraint that triggers a contest, a vital
stat a single blow may not overshoot — used to live scattered across module
frozensets and name conventions inside the guard layer. This table gathers it
into one piece of world config, seeded from engine defaults and optionally
widened per scenario.

Two invariants make it safe:

- **Additive only.** A scenario (or the generator) can *widen* a class — mark
  `gems` as currency, `sanity` as capped — but never remove an engine default.
  The LLM can never loosen a guard by reclassifying a prop, because the table
  is built at load time from trusted content, never from a proposal.
- **Config, not log.** Like `space`, the table is immutable during play and is
  passed to `genesis`/`replay` rather than recorded in the snapshot, so replay
  equality (`tests/test_replay.py`) is untouched: two worlds with the same log
  have equal snapshots regardless of their prop-class tables.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

# Engine defaults — the semantics every world has before a scenario adds more.

# Countable wealth: a bare positive modify_num on these is money from nowhere;
# increases must arrive via transfer_num, which debits the payer in the same
# effect. Kept broad so common denominations are conserved without any scenario
# declaration; exotic currencies (a heist's "shards") are declared per scenario.
_DEFAULT_CURRENCY = frozenset(
    {
        "coins", "coin", "gold", "silver", "copper", "money", "cash",
        "gems", "gem", "credits", "tokens", "marks", "crowns", "shillings",
        "pennies", "pence",
    }
)

# Terminal facts about a character: nobody *declares* these — death is the
# engine's casualty rule, never a set_prop.
_DEFAULT_TERMINAL = frozenset({"dead"})

# Conditions that take away a character's legs and hands (contest / restraint
# guards key off these).
_DEFAULT_RESTRAINT = frozenset({"immobilized", "bound"})

# Vital stats a single hostile change may not overshoot, mapped to the prop that
# names their maximum. An empty string means "no max prop — cap by the current
# value instead". The magnitude guard reads this.
_DEFAULT_CAPPED: Mapping[str, str] = {"hp": "hp_max", "health": "health_max"}


def _as_str_set(value: Iterable[str] | str | None) -> frozenset[str]:
    """Coerce a declaration into a set of keys.

    A lone string is one key, not an iterable of characters — `frozenset("hp")`
    would silently become {'h', 'p'}, so a scenario that wrote `currency: hp`
    instead of `currency: [hp]` must not be split apart. A None (an empty YAML
    sub-key, `currency:`) is an empty declaration, not a crash.
    """
    if value is None:
        return frozenset()
    if isinstance(value, str):
        return frozenset({value})
    return frozenset(value)


@dataclass(frozen=True)
class PropClasses:
    currency: frozenset[str] = _DEFAULT_CURRENCY
    terminal: frozenset[str] = _DEFAULT_TERMINAL
    restraint: frozenset[str] = _DEFAULT_RESTRAINT
    capped: Mapping[str, str] = field(default_factory=lambda: dict(_DEFAULT_CAPPED))

    @classmethod
    def defaults(cls) -> PropClasses:
        return cls()

    def extend(
        self,
        *,
        currency: Iterable[str] | str | None = (),
        terminal: Iterable[str] | str | None = (),
        restraint: Iterable[str] | str | None = (),
        capped: Mapping[str, str] | None = None,
    ) -> PropClasses:
        """A copy with scenario-declared keys added. **Additive only**: a class
        can be widened, never narrowed or remapped. The set classes union in;
        `capped` adds only *new* vital stats — a declaration keyed on an existing
        stat (e.g. remapping `hp` to some other prop) is ignored here so content
        can never silently loosen a built-in cap (`gen/validate.py` rejects it
        outright with a message)."""
        merged_capped = dict(self.capped)
        for key, max_prop in (dict(capped) if capped else {}).items():
            merged_capped.setdefault(key, max_prop)
        return PropClasses(
            currency=self.currency | _as_str_set(currency),
            terminal=self.terminal | _as_str_set(terminal),
            restraint=self.restraint | _as_str_set(restraint),
            capped=merged_capped,
        )

    def is_currency(self, key: str) -> bool:
        return key in self.currency

    def is_terminal(self, key: str) -> bool:
        return key in self.terminal

    def is_restraint(self, key: str) -> bool:
        return key in self.restraint

    def is_capped(self, key: str) -> bool:
        return key in self.capped

    def cap_reference(self, entity, key: str) -> float | None:
        """The most a single hostile change to `key` may remove from `entity`:
        its declared max for that stat (e.g. `hp_max`) if set, else the current
        value of the stat, else None (unknown — impose no cap). A positive
        number; zero/negative/non-numeric readings are ignored so the guard
        never blocks on a stat it can't reason about."""
        if key not in self.capped:
            return None
        max_key = self.capped[key]
        for candidate in (max_key, key):
            if not candidate:
                continue
            value = entity.props.get(candidate)
            if isinstance(value, bool):
                continue
            if isinstance(value, (int, float)) and value > 0:
                return float(value)
        return None
