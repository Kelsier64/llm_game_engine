# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Language

- **The user converses in Traditional Chinese (zh-TW) — reply to them in Chinese.**
- The game itself is English: all prompts (`llm/prompts.py`), guard/rejection
  messages, rendered views, scenario content, and gameplay output are in
  English. Keep new code and content English; keep conversation with the user
  Chinese.

## Commands

```bash
uv sync                                          # install deps (incl. dev group)
uv run pytest                                    # full test suite (no API key needed)
uv run pytest tests/test_pipeline.py -q          # single file
uv run pytest tests/test_pipeline.py::test_multi_step_plan_is_atomic  # single test
uv run python -m engine.io.cli scenarios/demo.yaml   # play (needs Azure creds in .env)
```

- No linter/formatter is configured; match the surrounding code style.
- On Windows set `PYTHONIOENCODING=utf-8` when driving the engine from a
  script, or non-ASCII output breaks cp1252.
- Live-model acceptance: don't play the CLI by hand. Script a fixed intent
  sequence into `GameEngine.submit_intent()` and print the event log (this
  repo's standard playtest method; scripts go in the scratchpad, never
  committed). Show the log contents to the user.
- Commit convention: one commit per development phase, straight to `main`,
  titled `Phase N: <summary>`.

## Subagents (division of labor)

Two subagents in `.claude/agents/`; launch via the Agent tool with the
matching `subagent_type`. None of them modifies engine code — fixes always
land in the main thread.

- **player** — experience feedback. Plays a scenario adaptively in several
  play styles (explorer, thief, chaos agent...) against the live model and
  returns rubric scores, ranked experience improvements, and a symptom
  list for handoff — no root-causing. Use for "try playing it / how does
  it feel", especially on a freshly generated scenario.
- **playtester** — QA and diagnosis. Runs fixed intent sequences against
  the live model, captures transcripts, and root-causes anomalies to
  file:line. Use for "verify this feature / regression-test this fix /
  stress this play style". It knows the harness pattern, the historical
  bug watch-list, and the accepted-by-design list (don't re-litigate
  those).

New scenarios/characters are produced by the generator, not a subagent:
`uv run python -m engine.io.generate "<brief>"` (see `src/engine/gen/`).
Prefer subagents over inline playtesting to keep the main context small;
playtest inline only when iterating tightly on a fix you just made. Typical
chain for new content: `engine.io.generate` → player → fix in main thread →
playtester to regression-test.

## Core invariants (read before changing anything)

**The LLM proposes; the engine adjudicates.** LLM output is only ever a
proposal. The single path that mutates world state is `WorldState.commit()`.
Never add a shortcut that lets LLM output write state directly.

**The event log is the only canon.** `WorldState` is a projection of the
append-only log: save = log (SQLite), load = replay (`WorldState.replay`).
Any new effect must keep the replay-snapshot-equality property in
`tests/test_replay.py` true.

**Guards live in the validation layer, not the prompt.** Model misbehavior
(stage directions inside speak, phantom target_ids, speaking to absent
characters, malformed output) is blocked by deterministic checks in
`resolve/expand.py` or the pipeline; prompt rules (`llm/prompts.py`) only
lower the frequency. Rejected proposals loop back with reasons, so
"rejection + a clear English reason" is the model's correction signal.

## The full path of one action (the key cross-file flow)

`api.py:submit_intent()` → `resolve/pipeline.py:resolve()`:

1. `resolve/view.py` renders the actor's snapshot + recent events
   (conversation context comes from the event log, not the perception
   buffer — the latter gets drained).
2. The proposer agent outputs a `Proposal` (`llm/schemas.py`) = an **ordered
   step plan**, one independent event per step.
3. `_plan()` dry-runs each step on `world.fork()` (a throwaway copy):
   each effect passes the guard registry (`resolve/guards.py` — one rule
   per function; consent, restraint, reach, key possession, currency
   conservation, no death declarations) then `expand.py` expands movement
   (A*) → steps with Custom effects **or** guard-flagged sensitive effects
   (create_entity, touching another entity's state, keyless unlock,
   revival, unheld destroy) pass a small-model plausibility + legitimacy +
   bookkeeping review → hostile steps (negative modify_num / restraint
   set_prop on a present, living, unrestrained character) get a
   contest-referee ruling (lands / partial / avoided; the referee's note
   replaces the step note) → fork commits thread state between steps. Any
   failing step rejects the whole plan for retry; the canonical log stays
   clean (all-or-nothing). An "avoided" contest is not a rejection — the
   attempt commits with its toll stripped.
4. Only when everything passes does each step commit to the real world;
   `api.py` publishes event by event.
5. The narrator gets only the summary_notes; its prompt forbids adding facts
   the notes don't state.

**Players and NPCs share this pipeline** — there is no player-special branch
in the engine; the player is just an agent whose intents come from the
keyboard.

Non-LLM direct changes (frontends, scripts, scenario logic) go through
`GameEngine.apply_effects()` / `set_prop()` / `modify_num()` — still
commit + publish, so perception, wake-ups, death rules and the save file all
see them. Never call `world.commit()` directly (it bypasses publish). CLI
equivalents: `/props <id>`, `/set <id> <key> <value>`.

## Non-obvious parts of NPC scheduling (api.py)

- Event-driven, no global tick. NPC actions don't advance the clock
  (`advance_clock=False`); they live "inside" the time the player's actions
  consume.
- **Reactive wake-ups**: `_wake_listeners()` in `_publish()` pulls relevant
  characters' next turns forward to now. Trigger classes: targeted speech
  (wakes the target), **witnessing a salient event** (co-located characters
  see a theft transfer / attack custom / wounding modify_num / a **character
  arriving via create_entity** — bystanders look up), and **cross-location
  departure** (wakes those left behind to decide about pursuit). Within-room
  movement and silent set_prop are not salient and never rouse the room.
  Without this layer, NPC idle timers made them ignore greetings, thefts, and
  newcomers (all real bugs).
- Two caps in `catch_up_npcs` keep reactive wakes from drowning the player
  (NPC turns don't advance the clock, so co-located NPCs re-arm each other in
  one frozen instant): `max_turns=8` is the global backstop; `max_turns_per_npc=1`
  holds each NPC to one turn per catch-up (the posse still forms — different
  NPCs each react — but nobody thanks you for the same drink four times). A
  capped NPC's extra wake is deferred a minute to the next catch-up.
- NPCs away from the player's location run in schedule mode (no LLM call)
  and catch up in one shot on re-encounter — that's the cost valve.
  Exception: a *player-caused* reactive wake-up (`_reactive_wakes`) takes a
  real turn even off-screen, so a steal-and-flee bundled into one plan
  can't silently demote its witnesses. NPC-caused wake-ups are not exempt —
  otherwise two off-screen NPCs re-arm each other into an endless
  budget-burning conversation (real playtest finding).
- NPC starting personality comes from the scenario YAML `mind:` block
  (long-term memory + initial plans, `io/scenario.py:NpcSeed`). Un-seeded
  NPCs act unhinged (e.g. grabbing the player's sword at game start).

## Test conventions

- `core/` has zero LLM dependencies; unit-test it directly.
- Pipeline tests use `make_agents()` + `proposer_stub()` from
  `tests/test_pipeline.py` (a FunctionModel replaying proposals in order;
  accepts a single-step dict or `{"steps": [...]}`); NPC decisions use
  `TestModel(custom_output_args=...)`.
- Fixtures live in `tests/conftest.py` (`world`: forest + castle + hero +
  sword). Some test fixture data is intentionally Chinese — it exercises
  non-ASCII handling; don't "fix" it.
- The live model appears only in manual acceptance; the test suite never
  needs an API key.

## Gotchas

- This pydantic-ai version's retry parameter is `Agent(retries=N)`; there is
  no `output_retries`.
- Effects are a discriminated union on the `type` field (`core/effects.py`);
  live models occasionally emit the malformed `{"move_to": {...}}` shape —
  the pipeline already converts `UnexpectedModelBehavior`/`ValidationError`
  into a retryable rejection. Don't let new agent calls bypass that
  protection.
- `perception.drain()` is consuming; a buffer reads once. After the CLI
  prints the player's observations it's empty.
- Landmark anchors (like the long table) are usually blocked tiles; A*
  (`core/pathfind.py`) walks to an adjacent tile automatically, and items
  can sit on blocked tiles.
- Containers: the view (`resolve/view.py`) reveals contents only of
  **unlocked, non-character** containers (drawers, cabinets). A character's
  inventory is private (no seeing into pockets). A locked container hides
  its contents and blocks taking; unlocking = holding the key →
  `set_prop(container, "locked", false)`. Convention: a lock's `key_id`
  prop names its key entity — the guard enforces possession
  deterministically (no key → rejection; lock without `key_id` → review
  instead). Taking from an inanimate container
  is a direct reach-in; taking from a **living character** requires their
  consent (corpses are searchable). A character with `immobilized`/`bound`
  set can speak but not walk or handle items (deterministic guard in
  `expand.py`); restrain = custom + `set_prop`, free = set false.
- Money/countable resources are numeric props moved with `transfer_num`
  (atomic debit+credit; overdraw rejected; never move a whole purse). A
  bare positive `modify_num` on a currency prop is rejected by a guard —
  conservation is structural since Phase 10. Consumables get `destroy`
  when used up (prompt convention). Numeric props live as floats; the view
  renders whole values without the `.0` (`fmt_prop_value`).
- Which prop keys count as currency / terminal / restraint / capped is
  `world.prop_classes` (`core/prop_classes.py`, Phase 12), not module
  constants: engine defaults + additive per-scenario `prop_classes:` YAML
  (LLM can't loosen it). It's config passed to genesis/replay (like `space`),
  never in `snapshot()`. Combat magnitude is engine-owned, not attacker-worded:
  a hostile `modify_num` on a capped prop (`hp`) can't exceed the target's
  `hp_max` (or current value if unset) — per-effect *and* summed per step
  (`hostile_magnitude_is_capped` + `magnitude_batch_problem`). The contest
  referee picks a tier (`avoided/grazed/solid`); `_CONTEST_MULTIPLIER` turns it
  into the delta multiplier. Give scenario characters `hp` **and** `hp_max`.
- `Transfer` guards against re-delivering an item to a holder who already has
  it (the "phantom mug" — fiction moving while state stays), and a single
  commit can't `Transfer` the same item twice or `CreateEntity` the same id
  twice (both silently overwrote before). A fresh serving = a new
  `create_entity`, not another transfer of the one mug.
- Novel props ("wet", "cursed") should carry `SetProp.description` — stored
  in `Entity.prop_meta`, rendered in views, and read by the reviewers — so
  emergent state keeps its meaning after the creating event scrolls away.
- Scenarios: `demo.yaml` (forest combat), `tavern.yaml` (multi-NPC ensemble +
  trade), `manor.yaml` (container exploration + unlocking), `dockyard.yaml`
  (night smuggling: locked strongbox + key, bribe money, stealth/witness
  dynamics). Playtest history and fix log: `docs/playtest_report.md`.
- Generate new content instead of hand-writing YAML: `src/engine/gen/` holds
  a scenario/character generator (LLM proposes, offline validator adjudicates
  — same split as the action pipeline). CLI:
  `uv run python -m engine.io.generate "<brief>"` → `scenarios/<name>.yaml`.
  In-game `/spawn <brief>` generates a character and drops it into the
  player's location at runtime. Characters carry a `pronouns` prop so the
  game refers to them consistently.
- Action suggestions (`src/engine/agents/suggest.py`): each turn the CLI
  offers a numbered menu of 2-4 small-model-generated candidate intents;
  the player types a number to pick one or types freely as always. A pick
  is just intent text — it re-enters through `submit_intent` and the full
  propose/adjudicate pipeline, carrying no authority (the "LLM proposes,
  engine adjudicates" invariant holds by construction). The suggester is an
  optional attachment (`GameEngine.attach_suggester` / `suggest_actions`),
  not part of `AgentSet`; a failed call degrades to an empty menu and never
  blocks input. `/hints on|off` toggles it (default on; off = no per-turn
  LLM call).
