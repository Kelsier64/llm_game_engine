# Architecture

An LLM-driven, high-freedom world simulation engine built on one principle:
**the LLM proposes; the engine adjudicates.** Players and NPCs express any
action in free text; an LLM converts intent into structured effect proposals;
a deterministic core validates and commits them to an append-only event log.
Freedom comes from never enumerating actions; consistency comes from the LLM
never mutating state directly.

- [Layered overview](#layered-overview)
- [Package layout](#package-layout)
- [The deterministic core (`core/`)](#the-deterministic-core-core)
- [The resolve pipeline (`resolve/`)](#the-resolve-pipeline-resolve)
- [LLM configuration (`llm/`)](#llm-configuration-llm)
- [Agent minds (`agents/`)](#agent-minds-agents)
- [The engine facade (`api.py`)](#the-engine-facade-apipy)
- [IO layer (`io/`)](#io-layer-io)
- [Life of one action](#life-of-one-action)
- [Time model](#time-model)
- [Testing strategy](#testing-strategy)
- [Invariants checklist](#invariants-checklist)

## Layered overview

```
                 ┌──────────────────────────────────────────┐
                 │  io/  — CLI frontend, YAML scenarios,    │
                 │         SQLite save (event log)          │
                 └───────────────────┬──────────────────────┘
                                     │ submit_intent / apply_effects
                 ┌───────────────────▼──────────────────────┐
                 │  api.py — GameEngine: publish, wake-ups, │
                 │  NPC scheduler, off-screen simulation    │
                 └───────┬──────────────────────┬───────────┘
        NPC/director     │                      │  every action
    ┌────────────────────▼───┐        ┌─────────▼────────────────┐
    │  agents/ — NpcMind,    │        │  resolve/ — pipeline:    │
    │  MemoryStore,          │  intent│  proposer → dry-run      │
    │  PerceptionService,    ├───────►│  validation → commit →   │
    │  Director              │        │  narrator                │
    └────────────────────────┘        └─────────┬────────────────┘
                 ┌──────────────────────────────▼──────────┐
                 │  llm/ — pydantic-ai agents, schemas,    │
                 │  prompts, Azure model tiers             │
                 └──────────────────────────────────────────┘
                 ┌──────────────────────────────────────────┐
                 │  core/ — WorldState, Effect algebra,     │
                 │  EventLog, SpaceGraph, Clock/Scheduler,  │
                 │  A* pathfinding.  ZERO LLM dependencies. │
                 └──────────────────────────────────────────┘
```

Two hard rules shape everything:

1. **Single mutation path.** The only code that changes world state is
   `WorldState.commit()`. LLM output is always a *proposal* that must survive
   validation first.
2. **The event log is the only canon.** `WorldState` is a projection of the
   append-only log. Save = the log (SQLite); load = full replay
   (`WorldState.replay`). Any new effect must preserve the
   replay-snapshot-equality property (`tests/test_replay.py`).

## Package layout

```
src/engine/
├── api.py            # GameEngine facade: publish, scheduling, wake-ups
├── core/             # deterministic kernel — no LLM imports
│   ├── entity.py     # Entity, Tile, kind constants, SYSTEM_ACTOR
│   ├── space.py      # Location, Landmark, Exit, SpaceGraph
│   ├── clock.py      # GameClock, Scheduler (min-heap wake-ups)
│   ├── effects.py    # the 9-effect discriminated union
│   ├── events.py     # Event, EventLog, JSON (de)serialization
│   ├── world.py      # WorldState: commit / fork / genesis / replay
│   └── pathfind.py   # A* on location grids
├── resolve/          # intent → validated events
│   ├── pipeline.py   # resolve(): proposer loop, dry-run plan, narrator
│   ├── guards.py     # the guard registry: one rule per function
│   ├── expand.py     # movement expansion; dispatches to the registry
│   └── view.py       # actor snapshot & recent-events rendering
├── llm/              # model plumbing
│   ├── models.py     # azure_model(tier) — large/medium/small
│   ├── prompts.py    # all instruction blocks (English)
│   └── schemas.py    # Proposal, PlannedStep, NpcDecision, verdicts
├── agents/           # minds above the pipeline
│   ├── npc.py        # NpcMind: perceive → decide → act loop
│   ├── memory.py     # MemoryStore: long-term / plans / episodic
│   ├── perception.py # PerceptionService: event routing & buffers
│   └── director.py   # Director: ambient narrative injection
└── io/
    ├── cli.py        # terminal REPL frontend
    ├── scenario.py   # YAML → Scenario (space, entities, NPC seeds)
    └── persistence.py# SaveFile: SQLite append-only event log
```

## The deterministic core (`core/`)

`core/` has **zero LLM dependencies** — no prompts, no agents, no IO. It is
unit-tested directly and never needs an API key.

### Data model

**`Entity`** (`entity.py`) is the universal object: characters, items, and
props are all entities.

| Field | Meaning |
|---|---|
| `id`, `kind`, `name`, `description`, `tags` | identity (`kind` ∈ `character` / `item` / `prop`) |
| `props: dict[str, str\|int\|float\|bool]` | all mutable state (hp, coins, `locked`, `dead`, …) |
| `prop_meta: dict[str, str]` | one-line meaning per novel prop key (written via `SetProp.description`), so emergent state stays interpretable after its event scrolls out of context |
| `location_id` + `tile` | placed in the world, **or** |
| `container_id` | inside another entity — never both (placement exclusivity) |

**Space** (`space.py`) is a two-layer model, immutable during play:

- **Semantic layer** — what the LLM reasons about: `Location` (name,
  description), named `Landmark`s (anchor tile + description), named `Exit`s
  (one-way; `position` tile here, `arrival` tile there).
- **Geometric layer** — what the engine manages: each `Location` is a
  `width × height` tile grid with a `blocked` set; `walkable()` =
  in-bounds ∧ not blocked. `SpaceGraph` holds all locations.

Landmark anchors are often blocked tiles (a well, a long table); A*
deliberately paths to the nearest adjacent walkable tile, and items may sit
on blocked tiles.

### The effect algebra (`effects.py`)

Every world change is one of nine effect types — a closed, Pydantic
discriminated union on `type`:

| Effect | Fields | Applied semantics |
|---|---|---|
| `move_to` | entity, location, tile | place at tile; clears containment |
| `transfer` | entity, `to_container_id` or (location, tile) | into a container, or drop to ground |
| `set_prop` | entity, key, value | set one prop |
| `modify_num` | entity, key, delta, min/max | additive numeric change with clamping; missing prop = 0 |
| `transfer_num` | from, to, key, amount>0 | atomic debit+credit of a numeric prop; conserved by construction, overdraw rejected |
| `create_entity` | full `Entity` | materialize (may be unplaced) |
| `destroy` | entity | remove; contents spill to where it was |
| `speak` | entity, utterance, `target_id?` | pure event — no state change, observers hear it |
| `custom` | description, `entity_ids` | escape hatch for outcomes the algebra can't express; no state change by itself |

`custom` carries narrative weight only; mechanical consequences must be
paired `set_prop`/`modify_num` (e.g., combat = `custom` describing the blow +
`modify_num(hp, -N, minimum=0)`). Steps containing custom effects — or any
structured effect a guard flags as sensitive (creating entities, touching
another entity's state, unlocking a lock with no known key, reviving,
destroying something unheld) — additionally pass a small-model review in
the pipeline that judges plausibility, *legitimacy* (provenance of gains,
possession of means, magnitude sanity) and *bookkeeping*: any state change
the description or note claims but no effect performs (`unbacked_claims`)
rejects the plan — the "ghost success" guard.

**Contested acts get a referee.** A step that harms or restrains another
present, living, unrestrained character (negative `modify_num`, or
`set_prop(immobilized/bound, true)` — deterministic trigger, so friendly
acts cost nothing) is adjudicated by the contest agent before commit:
`lands` (full effect), `partial` (numeric harm halved, restraints fail),
or `avoided` (mechanical toll stripped; the attempt still commits as an
event). The referee's note replaces the step note so the log states the
true outcome. This is a reflex-level ruling only — the defender's
considered response happens on their own reactively-woken turn. Helpless
targets (dead, bound, absent) get no ruling: the act simply lands.

Money and countables are numeric props moved between entities with
`transfer_num` — conservation is structural (schema debits the payer in
the same effect) and a bare positive `modify_num` on a currency prop is
rejected by a guard, not just discouraged by prompt. Consumables get
`destroy` when used up (prompt convention).

### Events and the log (`events.py`)

An `Event` is an atomic bundle: `seq` (strictly increasing), `game_time`,
`actor_id`, `effects`, plus the original free-text `intent`, a third-person
factual `note` (consumed by perception and narration), and a `location_id`
visibility scope (`None` = global, e.g. weather). `EventLog.append` enforces
seq continuity; `event_to_json`/`event_from_json` round-trip for persistence.

### `WorldState` (`world.py`)

The stateful projection: `space` + `clock` + `log` + `entities`.

- **`commit(actor_id, effects, intent, note, location_id) → Event`** — the
  single mutation path. Validates *all* effects first (entity existence,
  walkability, containment-cycle check, numeric-prop check…); any problem
  raises `ApplyError` with the full problem list and **nothing** is applied.
  Otherwise applies each effect, stamps an `Event`, appends to the log.
- **`fork()`** — throwaway deep copy (same space/clock, empty log) used to
  dry-run multi-step plans before touching the canonical world.
- **`genesis(space, entities, start_time)`** — the initial population is
  itself event #0 (`create_entity` batch by `$system`), so the log alone
  reconstructs everything.
- **`replay(space, events, start_time)`** — rebuild by re-committing every
  event; deterministic, verified by snapshot equality in tests.
- Queries: `entities_at()`, `contents()`, and `resolved_position()` (follows
  the container chain up to a placed entity). `snapshot()` emits
  deterministic JSON for replay tests.

### Clock and scheduler (`clock.py`)

`GameClock` only moves forward (`advance_to` rejects going back).
`Scheduler` is a min-heap of `(game_time, tie, key)` wake-ups keyed by actor
id; re-scheduling a key supersedes older entries (stale heap entries are
skipped on pop rather than deleted). This is the entire basis of the
event-driven time model — there is no global tick.

### Pathfinding (`pathfind.py`)

`astar(location, start, goal, extra_blocked)` — 4-directional A* with a
Manhattan heuristic. If the goal tile itself is blocked (landmark anchors),
it targets the nearest adjacent walkable tile. Returns the inclusive tile
path or `None` if unreachable. `extra_blocked` lets the expansion phase
avoid dynamic obstacles without rebuilding the `Location`.

## The resolve pipeline (`resolve/`)

`resolve/pipeline.py: resolve(actor_id, intent)` turns free text into
committed events. **Players and NPCs share this path** — there is no
player-special branch anywhere in the engine.

```
intent ──► render view + recent events (view.py)
       ──► proposer agent ──► Proposal = ordered [PlannedStep]
       ──► _plan(): dry-run on world.fork()
       │      per step: expand_effects() guards ──reject──┐
       │                custom plausibility + claims audit ──reject──┤
       │                contest referee (hostile acts) ─ adjudicates │
       │                fork.commit() (ApplyError) ──reject──┤
       │                                                    │
       │   any rejection: whole plan discarded, problems ───┘
       │   fed back to the proposer (up to 3 total attempts)
       ──► all steps pass → commit each step to the REAL world
       ──► narrator renders 1–3 second-person sentences from summary notes
```

Key properties:

- **All-or-nothing plans.** A `Proposal` is an ordered list of
  `PlannedStep`s (effects + `summary_note` + `duration_minutes`). The fork
  threads state between steps so later steps see earlier ones; any failing
  step rejects the *entire* plan. The canonical log never sees partial plans.
- **Rejection is the correction signal.** Problems (with clear English
  reasons) are appended to the next proposer prompt under
  `[Previous proposal rejected]`. Malformed output
  (`UnexpectedModelBehavior` / `ValidationError` — e.g. the live-model
  `{"move_to": {...}}` shape) is converted into the same retryable rejection,
  never a crash.
- **Guards are deterministic, prompts only reduce frequency.** All hard
  rules live in the guard registry (`guards.py`) / the pipeline, not in
  prompt text.

### Deterministic guards (`guards.py` + `expand.py`)

The rule layer is a **registry** (`resolve/guards.py`): one function per
rule, registered per effect type with `@guard(...)`, run in order before
the effect enters movement expansion. A guard passes, rejects with a
reason, rewrites the effect, flags the step for plausibility review, or
*settles* it (deterministically legitimate — later guards and review are
skipped). Adding a defence = adding one registered function, never growing
a match statement. `expand_effects(world, actor_id, effects)` then does
the purely mechanical part and returns effects + problems +
`review_reasons`:

- **Actor sanity** — exists, not dead, actually placed somewhere
  (`expand.py`).
- **Movement expansion** (`expand.py`) — a single proposed `move_to`
  becomes a full A* tile path; cross-location moves route via the exit
  (walk to exit position, cross, walk to arrival-side target). Destination
  occupied by another character → stop one tile short.
- **Transfer guards** — taking from another *living* character is rejected
  (requires their consent via interaction; corpses are searchable like any
  container); taking from a locked container is rejected (unlock first);
  pick-up/put-in auto-walks the actor to the item/container; drops default
  to the actor's current tile.
- **Restraint guard** — an actor with `immobilized`/`bound` set cannot
  move itself, transfer items, or move money (speak and custom struggles
  still work); the view shows a `bound` flag to others. Restraining
  someone = `custom` + `set_prop(target, "immobilized", true)`; freeing =
  set false.
- **Speech guards** — utterances that are *only* stage directions
  (`(nods)`, `*waves*`, `（點頭）`) are rejected (mixed speech + gesture is
  allowed); phantom `target_id`s are silently dropped (talking to air);
  speaking to an absent or dead target is rejected.
- **Custom guards** — every character named in `entity_ids` must be
  co-located, or the step is rejected.
- **Reach guard** — `set_prop`/`modify_num`/`destroy`/`transfer_num` on an
  entity that doesn't resolve to the actor's location is rejected (no
  unlocking a strongbox from another room).
- **Key guard** — `set_prop(locked, false)`: if the container's `key_id`
  prop names a key entity, the actor must (transitively) hold it — holding
  it settles the unlock with zero LLM cost, lacking it is a rejection; a
  lock with no known key goes to plausibility review instead.
- **Conservation guard** — a positive `modify_num` on a currency prop
  (`coins`, `gold`, …) is rejected outright: money moves via
  `transfer_num`. Taking money *from* a living character is rejected
  (consent, like items); from a corpse or unlocked container it's a
  reach-in; locked containers block it.
- **Death guard** — `set_prop(dead, true)` on another character is
  rejected: death is the engine's casualty rule, never a declaration.
  Reviving (`dead` → false) is flagged for review.
- **Destroy guard** — characters can never be `destroy`ed; consuming what
  you hold is free; destroying anything else is flagged for review.
- **Sensitivity flags** — `create_entity`, and `set_prop`/positive
  `modify_num` touching another entity, flag the step for the plausibility
  review even when no `custom` is present (hostile numeric tolls are
  settled for the contest referee instead, so combat isn't double-billed).

### View rendering (`view.py`)

`render_actor_view()` builds the actor's world snapshot for the proposer and
NPC minds: game time, self, location + standing tile, landmarks, exits,
co-located entities with ids/flags, own inventory, own status props.
**Container visibility rules** live here: unlocked non-character containers
list contents inline; locked containers hide them; a character's inventory is
always private (no seeing into pockets).

`render_recent_events(limit=6)` renders the last observable events (notes +
quoted speech) at the actor's location **from the event log** — not the
perception buffer, which is drained/consumed elsewhere. This is what makes
multi-turn conversation coherent.

## LLM configuration (`llm/`)

- **`models.py`** — `azure_model(tier)` builds a pydantic-ai
  `OpenAIChatModel` over `AzureProvider` from `.env`
  (`AZURE_OPENAI_ENDPOINT` / `AZURE_OPENAI_API_KEY`, deployment per tier via
  `AZURE_DEPLOYMENT_{LARGE,MEDIUM,SMALL}`). Three tiers: **large** (director,
  key scenes), **medium** (proposer; default fallback), **small**
  (plausibility review, routine NPC ticks).
- **`schemas.py`** — structured outputs: `Proposal` / `PlannedStep`,
  `PlausibilityVerdict` (`allowed` + `reason` + `unbacked_claims`),
  `ContestVerdict` (`outcome: lands|partial|avoided` + replacement `note` +
  `reason`), `NpcDecision` (`intent`, `new_memories: [MemoryWrite]`,
  optional `plans`, `wake_in_minutes`).
- **`prompts.py`** — all instructions, in English:
  - `PROPOSER_INSTRUCTIONS` — effect-usage conventions (single `move_to`,
    money via `transfer_num`, unlock requires held key, no stage
    directions in `speak`, minimal faithful effects, never propose death…)
    and how to react to rejections.
  - `NARRATOR_INSTRUCTIONS` — 1–3 second-person sentences, restate only the
    summary notes, never invent facts or other characters' reactions.
  - `NPC_DECISION_INSTRUCTIONS` — one first-person intent per turn, follow
    plans absent stimulus, actually answer when spoken to, react to threats,
    memory-importance scale.
  - `PLAUSIBILITY_INSTRUCTIONS` — two judgements: plausibility & legitimacy
    (reject physics violations / conjuring / affecting the absent, and
    check provenance of gains, possession of means, magnitude sanity;
    allow reasonable creativity) and the bookkeeping audit (list
    claimed-but-unbacked state changes; attempts need no backing).
  - `CONTEST_INSTRUCTIONS` — referee for hostile acts: weigh awareness,
    condition and situation; unaware/helpless defenders take it in full;
    rewrite the log note with the true outcome. Reflex ruling only.
  - `DIRECTOR_INSTRUCTIONS` — ambient-event injection rules (see below).

Note: this pydantic-ai version uses `Agent(retries=N)`; there is no
`output_retries`.

## Agent minds (`agents/`)

### PerceptionService (`perception.py`)

Subscribed to every published event. Routes observable lines
(`[MM-DD HH:MM] note`, `X said: "…"`) into per-character string buffers:
global events to everyone, located events to co-located characters, never to
the actor itself (you *remember* your own actions, you don't *observe* them).
It also tracks each character's last known location and synthesizes
"`X left for Y.`" lines at the origin on cross-location moves.
**`drain(actor_id)` is consuming** — one read empties the buffer; `peek()`
exists for diagnostics only.

### NpcMind (`npc.py`)

One `take_turn(engine) → minutes` cycle:

1. **Perceive** — `perception.drain()` + `render_actor_view()`.
2. **Recall** — `MemoryStore.render(query)` using the observations (or the
   view) as the retrieval query.
3. **Decide** — one LLM call → `NpcDecision`.
4. **Remember** — write `new_memories`, replace plans if provided.
5. **Act** — `engine.submit_intent(npc_id, decision.intent,
   advance_clock=False)` — the *same* pipeline as the player. Failures are
   themselves remembered ("I tried to … but failed (…)").
6. Return `duration + wake_in_minutes` as the next wake-up delay.

If the NPC was off-screen (`offscreen_since` set), the next turn injects an
idle-gap memo ("you went about your usual routine…") instead of pretending
no time passed.

### MemoryStore (`memory.py`)

Three tiers:

| Tier | Content | Source |
|---|---|---|
| `long_term` | standing knowledge, values, goals | scenario YAML `mind.long_term` seeds |
| `short_term` | current plans | YAML `mind.plans`, replaced by NPC decisions |
| `episodic` | dated experiences with importance 1–10 | written each turn |

Episodic retrieval scores `recency (0.98^hours) + importance/10 +
2 × relevance`, where relevance is character-bigram Jaccard similarity —
tokenizer-free so it works for Chinese text, and swappable for embeddings
later. Promotion/compaction (episodic → long-term) is reserved but not yet
implemented. NPCs *without* a `mind:` seed act unhinged (a real observed
failure mode) — always seed scenario NPCs.

### Director (`director.py`)

A pacing agent scheduled every `every_minutes` (default 120) of game time.
Each sweep it reads the last ~15 event notes and decides
(`DirectorCall.inject`) whether to inject **one ambient narrative event**
(weather, distant sounds) via `engine.commit_world_event()` — a pure note
event with no effects. It never controls characters and never mutates entity
state.

## The engine facade (`api.py`)

`GameEngine(world, agents, save=None, player_id=None)` wires everything:

- **`submit_intent(actor_id, intent, advance_clock=True)`** — the canonical
  action path. Runs the resolve pipeline, publishes each committed event,
  then advances the clock by `max(1, duration_minutes)` (players only; NPC
  turns pass `advance_clock=False`).
- **`apply_effects()` / `set_prop()` / `modify_num()` /
  `commit_world_event()`** — the non-LLM mutation surface for frontends,
  scripts, and scenario logic. These still commit **and publish**, so
  perception, wake-ups, death rules and the save file all see them. Never
  call `world.commit()` directly — it bypasses publish.
- **`_publish(event)`** — append to `SaveFile`, fan out to subscribers
  (always including `perception.on_event`), then `_wake_listeners(event)`.
- **`attach_npc(mind)` / `attach_director(director)`** — register and
  schedule first turns.

### Reactive wake-ups (`_wake_listeners`)

Without this layer NPC idle timers made them ignore greetings and thefts
(both were real bugs). Salient events pull affected characters' next turns
forward to *now*:

| Trigger | Who wakes |
|---|---|
| Targeted speech | the target |
| Untargeted speech, `custom` acts, `transfer` (theft/handoff), `transfer_num` (money changing hands), wounding `modify_num` / `destroy` | subjects involved **and** all co-located bystanders (witnessing) |
| Cross-location departure | everyone left behind at the origin (pursuit decision) |

Within-room movement and silent `set_prop` are *not* salient and never rouse
the room. Actors never wake themselves; dead NPCs are skipped.
*Player-caused* reactive wake-ups are marked (`_reactive_wakes`) and exempt
from the off-screen skip for that one turn — a steal-and-flee bundled into
a single plan cannot demote its witnesses to schedule mode just because the
thief already left. NPC-caused wake-ups get no exemption: two off-screen
NPCs chatting would otherwise re-arm each other's flag every turn and burn
LLM budget forever.

### `catch_up_npcs(max_turns=8)`

Pops due wake-ups from the scheduler until none remain or the cap is hit
(the cap stops two NPCs reactively waking each other into an endless
conversation). Special keys: the director sweep. For each due NPC:

- **On-screen** (same location as the player) or **reactively woken**: run
  `take_turn()` (LLM call), reschedule by its returned delay.
- **Off-screen** (and not reactive): **no LLM call** — `mark_offscreen()`,
  reschedule +60 min. This is the cost valve; the NPC catches up in one
  shot (idle-gap memo) on re-encounter.

NPC actions never advance the global clock — they live "inside" the time the
player's action consumed.

## IO layer (`io/`)

### Persistence (`persistence.py`)

`SaveFile` = one SQLite table: `events(seq INTEGER PRIMARY KEY, body TEXT)`.
The save file **is** the event log — no snapshots. `append(event)` /
`load_events()`; loading rebuilds the world with `WorldState.replay()`.

### Scenarios (`scenario.py`)

YAML → `Scenario(name, space, entities, start_time, player_id, npc_seeds)`.
Schema: `name`, `start_time`, `locations` (size, blocked tiles, landmarks
with anchors, exits with `to`/`position`/`arrival`), and `entities` (kind,
tags — exactly one entity must carry the `player` tag —, location/tile or
`container`, props, and for NPCs a `mind:` block → `NpcSeed(long_term,
plans)`). The caller turns the entity list into the genesis event via
`WorldState.genesis()`.

Shipped scenarios: **demo.yaml** (forest combat, patrol NPC, death),
**tavern.yaml** (multi-NPC ensemble, coins-as-props trade, theft detection),
**manor.yaml** (container exploration, key/lock asymmetry, guardian NPC),
**dockyard.yaml** (night-time smuggling: three seeded NPCs, a locked
strongbox + key, bribe money, stealth/social/witness dynamics).

### CLI (`cli.py`)

Thin REPL: catch up NPCs → print `render_actor_view` + drained perception →
read input → slash command or `submit_intent` → catch up NPCs → drain →
check player `dead`. Slash commands: `/look`, `/props <id>`,
`/set <id> <key> <value>` (routes through `engine.set_prop`, so it's a real
event), `/quit`. Entry:
`uv run python -m engine.io.cli scenarios/demo.yaml [--save saves/x.db]`.
On Windows set `PYTHONIOENCODING=utf-8` when driving the engine from a
script.

## Life of one action

Player types "buy an ale from the barkeep":

1. `cli.py` → `engine.submit_intent(player_id, text)`.
2. `pipeline.resolve()` renders the tavern view + last 6 log events; the
   proposer returns a plan, e.g. step 1: `speak` to Gorm; step 2:
   `transfer_num(player → gorm, coins, 2)` + `transfer(ale → player)`.
3. `_plan()` dry-runs both steps on a fork — `expand.py` checks Gorm is
   present and alive, walks the player to the bar if needed, verifies the
   ale isn't inside a locked container; the fork commits thread state
   between steps. A bad step (say, phantom `ale_2`) rejects the whole plan
   and the proposer retries with the reason.
4. Each validated step commits to the real world; `_publish` appends both
   events to SQLite, buffers observable lines for Old Tobb across the room,
   and `_wake_listeners` pulls Gorm's turn forward (targeted speech + item
   transfer).
5. The narrator writes 1–3 second-person sentences from the summary notes.
6. The clock advances by the plan's duration; `catch_up_npcs()` runs — Gorm
   (woken, on-screen) takes a full LLM turn and replies; his reply is a
   `submit_intent` like any other.

## Time model

- **Event-driven, no global tick.** The world sleeps until the next
  scheduled wake-up; the clock jumps, never ticks.
- Only player actions advance the clock; NPC reactions happen "inside" that
  time slice.
- Reactive wake-ups (above) override idle schedules; the `max_turns=8` cap
  bounds each catch-up burst; off-screen scheduling bounds LLM cost.

## Testing strategy

| Layer | Approach |
|---|---|
| `core/` | pure unit tests (`test_world`, `test_replay`, `test_clock`, `test_pathfind`) — zero LLM |
| pipeline | `make_agents()` + `proposer_stub()` in `test_pipeline.py`: a `FunctionModel` replaying canned proposals in order (accepts a single-step dict or `{"steps": [...]}`) |
| NPC minds | `TestModel(custom_output_args=...)` for fixed `NpcDecision`s (`test_agents`) |
| director / off-screen | `test_director_offscreen.py` |
| scenario + save | `test_scenario_persistence.py` (YAML load, save/load round-trip) |
| live model | manual acceptance only — scripted intent sequences into `submit_intent()` (never hand-played), usually delegated to the dev subagents below; history in `docs/playtest_report.md` |

### Dev subagents (`.claude/agents/`)

Three Claude Code subagents divide the content/QA workflow; none of them
modifies engine code (fixes always land in the main thread):

- **scenario-designer** — authors new scenario YAMLs and validates them
  offline (loader + geometry + pathing, no API key).
- **player** — plays a scenario adaptively in several play styles against
  the live model and returns experience feedback + a symptom list (no
  root-causing).
- **playtester** — QA/diagnosis: runs fixed intent sequences against the
  live model, captures transcripts, root-causes anomalies to file:line.

Typical chain for new content: scenario-designer → player → fix in main
thread → playtester to regression-test.

Shared fixtures in `tests/conftest.py` (forest + castle + hero + sword).
Some fixture data is intentionally Chinese to exercise non-ASCII handling.
The suite never needs an API key.

## Invariants checklist

When changing the engine, keep these true:

1. All mutation goes through `WorldState.commit()`; LLM output is only ever
   a proposal.
2. Replay equality: `replay(log).snapshot() == live.snapshot()`
   (`tests/test_replay.py`).
3. Guards are deterministic code in the guard registry
   (`resolve/guards.py`)/the pipeline; prompts only reduce misbehavior
   frequency. New guards register in the registry, never as loose ifs.
4. Plans are atomic — a failing step rejects the whole proposal; the
   canonical log never records partial plans.
5. Frontend/script mutations use `GameEngine.apply_effects()` (or wrappers),
   never `world.commit()` directly, so publish/perception/wake-ups/save stay
   consistent.
6. New agent calls must convert `UnexpectedModelBehavior`/`ValidationError`
   into retryable rejections, not crashes.
7. `perception.drain()` consumes; conversation context for prompts comes
   from the event log (`render_recent_events`), not the buffer.
8. Placement exclusivity: an entity has (location, tile) *or* a container,
   never both; no containment cycles.
9. Resource conservation: currency/countable props move between entities
   only via `transfer_num`; a bare positive `modify_num` on a currency
   prop is rejected, and other sensitive structured effects (creation,
   touching another entity's state, keyless unlocks) at least pass the
   plausibility review.
