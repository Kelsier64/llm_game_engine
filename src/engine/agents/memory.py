"""Three-tier character memory with scored retrieval.

- long_term: relationships, values, standing goals (survives consolidation)
- short_term: current plans, refreshed by the character's own decisions
- episodic: dated experiences, retrieved by recency × importance × relevance

Relevance uses character-bigram overlap, which works reasonably for Chinese
text without a tokenizer; swapping in embeddings later only touches
`_similarity`.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class MemoryItem(BaseModel):
    text: str
    importance: int = Field(ge=1, le=10)
    created: datetime


def _bigrams(text: str) -> set[str]:
    stripped = "".join(text.split())
    return {stripped[i : i + 2] for i in range(len(stripped) - 1)}


def _similarity(a: str, b: str) -> float:
    ba, bb = _bigrams(a), _bigrams(b)
    if not ba or not bb:
        return 0.0
    return len(ba & bb) / len(ba | bb)


class MemoryStore(BaseModel):
    long_term: list[str] = Field(default_factory=list)
    short_term: list[str] = Field(default_factory=list)
    episodic: list[MemoryItem] = Field(default_factory=list)

    def remember(self, text: str, importance: int, now: datetime) -> None:
        self.episodic.append(
            MemoryItem(text=text, importance=importance, created=now)
        )

    def set_plans(self, plans: list[str]) -> None:
        self.short_term = plans

    def retrieve(self, query: str, now: datetime, k: int = 8) -> list[MemoryItem]:
        """Top-k episodic memories by recency × importance × relevance."""

        def score(item: MemoryItem) -> float:
            hours = max(0.0, (now - item.created).total_seconds() / 3600)
            recency = 0.98**hours
            relevance = _similarity(query, item.text)
            return recency + item.importance / 10 + 2 * relevance

        ranked = sorted(self.episodic, key=score, reverse=True)
        return ranked[:k]

    def render(self, query: str, now: datetime, k: int = 8) -> str:
        parts: list[str] = []
        if self.long_term:
            parts.append(
                "Long-term memory:\n" + "\n".join(f"- {m}" for m in self.long_term)
            )
        if self.short_term:
            parts.append(
                "Current plans:\n" + "\n".join(f"- {p}" for p in self.short_term)
            )
        recalled = self.retrieve(query, now, k)
        if recalled:
            parts.append(
                "Things you recall:\n"
                + "\n".join(f"- [{m.created:%m-%d %H:%M}] {m.text}" for m in recalled)
            )
        return "\n\n".join(parts) if parts else "(no relevant memories)"
