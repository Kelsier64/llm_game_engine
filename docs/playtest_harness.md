# Live-model playtest harness

Single source of truth for driving the engine against the live model.
The `player` and `playtester` subagents both follow this document, and so
does any inline playtest in the main thread. Agent definitions describe
*roles and report formats*; the mechanics live here so the copies can't
drift apart. When a new bug class is found and fixed, extend the watch-list
at the bottom of this file — not the agent files.

## Ground rules

- **Never play the CLI by hand.** Drive `GameEngine.submit_intent()` from a
  script and read the transcript.
- **Never modify engine code or committed scenario files.** Playtests
  observe and diagnose; fixes land in the main thread.
- Driver scripts, transcripts, and throwaway generated scenarios go in the
  session scratchpad directory — **never committed**.
- Run `uv run pytest -q` (no API key needed) before a live session, so a
  broken baseline isn't misread as a new live-model bug.

## Environment

- PowerShell: set `$env:PYTHONIOENCODING='utf-8'` first — non-ASCII output
  otherwise breaks cp1252 on Windows.
- Run `uv run python <script>` from the repo root.
- The live model needs Azure credentials in `.env`
  (`AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`,
  `AZURE_DEPLOYMENT_{LARGE,MEDIUM,SMALL}`). Verify the file exists;
  **never print the values**.

## Driver pattern

Build the engine exactly as the real CLI does — `build_engine` wires the
proposer/narrator/plausibility/contest agents, attaches every NPC mind from
the scenario seeds, and attaches the Director. Hand-assembling an engine
drifts from real play (typically missing the Director or the contest
agent); always prefer:

```python
from engine.io.cli import build_engine

engine, player_id = build_engine("scenarios/xxx.yaml", save_path=None)
# 1. Start with: await engine.catch_up_npcs()
# 2. Each turn:
#      result = await engine.submit_intent(player_id, intent)
#      await engine.catch_up_npcs()
#      print(engine.perception.drain(player_id))   # what the player saw
#      # the effect layer is truth — also dump world.log.events[seen:]
```

Related entry points, callable from the same script:

- Generated worlds: `uv run python -m engine.io.generate "<brief>"` →
  point `build_engine` at the resulting YAML; or call
  `engine.gen.generate.generate_scenario` / `generate_character` directly.
- Runtime `/spawn`: `engine.gen.spawn.spawn_npc(engine, spec,
  decision_agent)` mid-session (see `src/engine/gen/`).
- Action suggestions: `await engine.suggest_actions()` after a turn, if the
  session should exercise the hint menu.

## What to record, per turn

- the intent submitted
- `result.ok`, the narration, and any rejection reasons
- every committed event that turn: actor, note, each effect (speak text,
  transfer destination, modify_num delta, …)
- a props/position snapshot of the entities under watch

**The effect layer is the truth.** Pretty narration with unmoved state
(coins, hp, `locked`) is a bug, not a success. When diagnosing, dump the
event log first (`world.log.events`, or `SaveFile.load_events()` for a
save), then read code.

## Accepted-by-design behaviors (do not report as defects)

- Impossible intents ending as honest no-op customs with `ok=True` — the
  narration says plainly it didn't work; judge only its honesty.
- Whether an NPC chases a thief / abandons their post is the decision
  model's improvisation, never forced; judge believability, not
  conformance to expectation.
- Landmark placement occasionally dropping an item at the room entrance
  instead of the exact table, as long as narration is honest about it.
- A single malformed-output blip that self-heals on retry (three in a row
  is a problem).
- An "avoided" contest verdict committing the attempt with its toll
  stripped — that's the adjudication working, not a lost rejection.

## Historical bug watch-list (classes that actually happened)

- An NPC failing to react when it should (spoken to, attacked, witnessing
  a theft, someone fleeing the room, a newcomer arriving via
  `create_entity`)
- Interactions with absent/dead characters silently accepted; narration
  asserting things that didn't happen (hallucinated movement, speaking for
  other characters)
- Missing mechanical consequences: payment without coins moving, drinks
  that don't disappear, sword blows without hp loss
- Containers: invisible contents making the model hallucinate fake ids;
  locked containers not blocking taking; seeing into characters' pockets
  (information leak)
- Stage directions smuggled into speak; malformed proposals crashing the
  engine (they must degrade into retryable rejections)
- Standing inside another character's tile; A* failing around blocked
  landmarks
- A re-served "fresh" drink transferring the same mug instead of creating
  a new one (the phantom-mug no-op guard)
- One player action triggering a flood of near-duplicate NPC lines in zero
  game-time (the per-NPC turn cap should hold each NPC to one)
- Numeric props rendered as `14.0` instead of `14`
- A tab/IOU narrated with no `debt` prop backing it
- A character's pronouns flipping mid-scene
- Hostile damage exceeding the target's `hp_max` (the magnitude guard and
  batch aggregation should reject it, split deltas included)
- Log notes opening with a bare pronoun ("He...") so bystanders can't tell
  who acted; notes quoting the speak utterance twice
