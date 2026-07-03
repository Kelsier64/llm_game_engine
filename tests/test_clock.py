from datetime import datetime, timedelta

import pytest

from engine.core import GameClock, Scheduler

T0 = datetime(1200, 5, 1, 8, 0)


def test_clock_cannot_go_backwards():
    clock = GameClock(T0)
    clock.advance_to(T0 + timedelta(minutes=5))
    with pytest.raises(ValueError):
        clock.advance_to(T0)


def test_scheduler_pops_in_time_order():
    sched = Scheduler()
    sched.schedule(T0 + timedelta(minutes=10), "npc_b")
    sched.schedule(T0 + timedelta(minutes=5), "npc_a")
    sched.schedule(T0 + timedelta(minutes=20), "player")
    assert sched.pop_next() == (T0 + timedelta(minutes=5), "npc_a")
    assert sched.pop_next() == (T0 + timedelta(minutes=10), "npc_b")
    assert sched.pop_next() == (T0 + timedelta(minutes=20), "player")
    assert sched.pop_next() is None


def test_reschedule_supersedes_earlier_entry():
    sched = Scheduler()
    sched.schedule(T0 + timedelta(minutes=5), "npc_a")
    sched.schedule(T0 + timedelta(minutes=15), "npc_a")  # action took longer
    assert sched.pop_next() == (T0 + timedelta(minutes=15), "npc_a")
    assert sched.pop_next() is None


def test_cancel():
    sched = Scheduler()
    sched.schedule(T0, "npc_a")
    sched.cancel("npc_a")
    assert sched.pop_next() is None
    assert len(sched) == 0
