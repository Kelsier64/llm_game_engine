"""Content generation: LLM proposes a scenario/character, the engine's
deterministic validators adjudicate it — the same "propose then adjudicate"
split the action pipeline uses, applied to authoring.

Nothing here touches the filesystem or the CLI: `spec` is the structured
output schema, `validate` the offline checks, `generate` the retry loop, and
`spawn` the runtime adapter that drops a generated character into a live game.
"""
