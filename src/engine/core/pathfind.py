"""A* pathfinding on a location's tile grid. Pure functions, no world state."""

from __future__ import annotations

import heapq

from engine.core.entity import Tile
from engine.core.space import Location

_DIRS: tuple[Tile, ...] = ((0, 1), (0, -1), (1, 0), (-1, 0))


def _manhattan(a: Tile, b: Tile) -> int:
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def astar(
    location: Location,
    start: Tile,
    goal: Tile,
    extra_blocked: frozenset[Tile] = frozenset(),
) -> list[Tile] | None:
    """Shortest 4-directional path from start to goal, inclusive of both ends.

    Returns None when unreachable. If the goal tile itself is not walkable
    (e.g. the anchor of a solid object), paths to the nearest adjacent
    walkable tile instead; the returned path then ends next to the goal.
    """

    def open_tile(t: Tile) -> bool:
        return location.walkable(t) and t not in extra_blocked

    if not location.in_bounds(start) or not location.in_bounds(goal):
        return None
    if start == goal:
        return [start]

    target = goal
    if not open_tile(goal):
        adjacent = [
            (gx + dx, gy + dy)
            for dx, dy in _DIRS
            for gx, gy in (goal,)
            if open_tile((gx + dx, gy + dy))
        ]
        if not adjacent:
            return None
        target = min(adjacent, key=lambda t: _manhattan(start, t))
        if start == target:
            return [start]

    frontier: list[tuple[int, int, Tile]] = [(0, 0, start)]
    came_from: dict[Tile, Tile] = {}
    cost: dict[Tile, int] = {start: 0}
    tie = 0

    while frontier:
        _, _, current = heapq.heappop(frontier)
        if current == target:
            path = [current]
            while current in came_from:
                current = came_from[current]
                path.append(current)
            path.reverse()
            return path
        for dx, dy in _DIRS:
            nxt = (current[0] + dx, current[1] + dy)
            if not open_tile(nxt):
                continue
            new_cost = cost[current] + 1
            if nxt not in cost or new_cost < cost[nxt]:
                cost[nxt] = new_cost
                came_from[nxt] = current
                tie += 1
                heapq.heappush(frontier, (new_cost + _manhattan(nxt, target), tie, nxt))
    return None
