"""CLI: generate a playable scenario YAML from a one-line theme brief.

Usage:
  uv run python -m engine.io.generate "night smuggling at a dockyard" \
      [--out scenarios/x.yaml] [--tier large] [--attempts 3] [--force]

The heavy lifting lives in `engine.gen`; this module is just argparse, progress
printing, and writing the validated result to disk.
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from pathlib import Path

import yaml

from engine.gen.generate import (
    GenerationFailed,
    build_scenario_agent,
    generate_scenario,
)
from engine.llm.models import azure_model


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return slug or "scenario"


def _progress(attempt: int, problems: list[str]) -> None:
    if problems:
        print(f"  attempt {attempt}: {len(problems)} issue(s) to fix")
        for p in problems:
            print(f"    - {p}")
    else:
        print(f"  attempt {attempt}: valid")


def write_scenario(data: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


async def _generate(brief: str, tier: str, attempts: int) -> dict:
    agent = build_scenario_agent(azure_model(tier))
    return await generate_scenario(
        agent, brief, max_attempts=attempts, on_progress=_progress
    )


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # Windows cp950 console guard
    except AttributeError:
        pass

    parser = argparse.ArgumentParser(
        description="Generate a scenario YAML from a theme brief"
    )
    parser.add_argument(
        "brief", help="theme brief, e.g. 'night smuggling at a dockyard'"
    )
    parser.add_argument(
        "--out", default=None, help="output path (default: scenarios/<name>.yaml)"
    )
    parser.add_argument(
        "--tier", default="large", choices=["large", "medium", "small"]
    )
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument(
        "--force", action="store_true", help="overwrite an existing output file"
    )
    args = parser.parse_args()

    print(f"Generating scenario for: {args.brief!r}")
    try:
        data = asyncio.run(_generate(args.brief, args.tier, args.attempts))
    except GenerationFailed as e:
        print("Generation failed after all attempts. Remaining problems:")
        for p in e.problems:
            print(f"  - {p}")
        raise SystemExit(1)

    out = (
        Path(args.out)
        if args.out
        else Path("scenarios") / f"{_slugify(data['name'])}.yaml"
    )
    if out.exists() and not args.force:
        print(f"Refusing to overwrite existing {out} (pass --force to replace).")
        raise SystemExit(1)
    write_scenario(data, out)
    print(f"Wrote {out}")
    print(f"Play it with: uv run python -m engine.io.cli {out}")


if __name__ == "__main__":
    main()
