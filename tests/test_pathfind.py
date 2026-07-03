from engine.core import Location, astar


def make_location(blocked=frozenset()) -> Location:
    return Location(id="l", name="l", width=10, height=10, blocked=set(blocked))


def test_straight_path():
    path = astar(make_location(), (0, 0), (3, 0))
    assert path == [(0, 0), (1, 0), (2, 0), (3, 0)]


def test_path_around_wall():
    # vertical wall at x=4 covering y=0..8, gap at y=9
    wall = {(4, y) for y in range(9)}
    path = astar(make_location(wall), (0, 0), (9, 0))
    assert path is not None
    assert path[0] == (0, 0) and path[-1] == (9, 0)
    assert not any(t in wall for t in path)
    assert (4, 9) in path  # forced through the gap
    # each step is 4-directional and adjacent
    for a, b in zip(path, path[1:]):
        assert abs(a[0] - b[0]) + abs(a[1] - b[1]) == 1


def test_unreachable_returns_none():
    wall = {(4, y) for y in range(10)}  # full wall
    assert astar(make_location(wall), (0, 0), (9, 0)) is None


def test_blocked_goal_paths_to_adjacent():
    # goal itself is solid (like a well); path should end next to it
    path = astar(make_location({(5, 5)}), (0, 5), (5, 5))
    assert path is not None
    end = path[-1]
    assert abs(end[0] - 5) + abs(end[1] - 5) == 1


def test_start_equals_goal():
    assert astar(make_location(), (2, 2), (2, 2)) == [(2, 2)]
