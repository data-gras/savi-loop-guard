"""Limits (defaults, ranges, live changes) and modes (shadow, enforce, fail-open, caps)."""
import pytest

from loop_guard import Decision, Limits, LoopDetected, LoopGuard, LoopGuardError, LoopType
from tests.helpers import call


# Limits

def test_defaults_match_the_hosted_product():
    limits = Limits()
    assert (limits.velocity_call_limit, limits.velocity_window_seconds, limits.pause_seconds) == (20, 30, 120)


@pytest.mark.parametrize("name,bad", [
    ("velocity_call_limit", 1), ("velocity_call_limit", 10_001),
    ("velocity_window_seconds", 4), ("velocity_window_seconds", 301),
    ("pause_seconds", 29), ("pause_seconds", 3601),
])
def test_headline_limits_enforce_the_hosted_ranges(name, bad):
    with pytest.raises(ValueError, match=name):
        LoopGuard(**{name: bad})


@pytest.mark.parametrize("name,good", [
    ("velocity_call_limit", 2), ("velocity_call_limit", 10_000),
    ("velocity_window_seconds", 5), ("velocity_window_seconds", 300),
    ("pause_seconds", 30), ("pause_seconds", 3600),
])
def test_range_edges_are_accepted(name, good):
    LoopGuard(**{name: good})


@pytest.mark.parametrize("bad", [
    {"max_steps": 0}, {"max_cost_usd": 0}, {"structural_call_limit": 0},
    {"tool_fuzzy_similarity_threshold": 0}, {"score_multiplier": 1}, {"score_action": "explode"},
    {"mode": "yolo"},
])
def test_other_bad_settings_are_rejected_with_a_clear_error(bad):
    with pytest.raises(ValueError):
        LoopGuard(**bad)


def test_limits_can_change_while_running_and_the_change_is_validated():
    guard = LoopGuard()
    guard.update_limits(actor="alice", velocity_call_limit=50)
    assert guard.limits.velocity_call_limit == 50
    with pytest.raises(ValueError):
        guard.update_limits(actor="alice", pause_seconds=5)
    assert guard.limits.pause_seconds == 120            # the bad change was not applied
    with pytest.raises(ValueError, match="unknown limit"):
        guard.update_limits(actor="alice", speed=1)


# Modes

def _trip_rate(guard):
    """Make 6 calls in 5 seconds with a limit of 5; return the Decision for the sixth."""
    decision = None
    for i in range(6):
        decision = guard.check_call(call("x", i, tool=f"t{i}"))
    return decision


def test_shadow_is_the_default_and_never_refuses():
    guard = LoopGuard(velocity_call_limit=5)
    assert guard.mode == "shadow"
    decision = _trip_rate(guard)
    assert decision.allowed is True                    # the call may go ahead...
    assert decision.would_refuse is True               # ...but the guard says it would have refused it
    assert decision.trips[0].kind == LoopType.VELOCITY


def test_enforce_refuses_the_call():
    guard = LoopGuard(velocity_call_limit=5, mode="enforce")
    decision = _trip_rate(guard)
    assert decision.allowed is False
    assert decision.blocking_trip.kind == LoopType.VELOCITY


def test_check_before_call_always_enforces_even_on_a_shadow_guard():
    guard = LoopGuard(velocity_call_limit=5, mode="shadow")
    with pytest.raises(LoopDetected):
        for i in range(6):
            guard.check_before_call(call("x", i, tool=f"t{i}"))


def test_shadow_still_simulates_the_pause_so_the_report_can_count_it():
    guard = LoopGuard(velocity_call_limit=5)
    _trip_rate(guard)
    decision = guard.check_call(call("x", 10, tool="t"))
    assert decision.allowed is True
    assert [t.kind for t in decision.trips] == [LoopType.PAUSED]


def test_mode_can_be_switched_at_runtime():
    guard = LoopGuard(velocity_call_limit=5)
    guard.set_mode("enforce", actor="alice")
    assert _trip_rate(guard).allowed is False


def test_calls_without_an_agent_id_are_ignored():
    guard = LoopGuard(velocity_call_limit=2, mode="enforce")
    for i in range(10):
        assert guard.check_call(call(None, i, tool="t")).allowed


# Fail open / closed

def _break(guard):
    def boom(event, enforce):
        raise RuntimeError("guard bug")
    guard._decide = boom


def test_fail_open_lets_the_call_through_when_the_guard_itself_breaks():
    guard = LoopGuard()
    _break(guard)
    assert guard.check_call(call("x")) == Decision()


def test_fail_closed_refuses_when_the_guard_itself_breaks():
    guard = LoopGuard(fail_open=False)
    _break(guard)
    with pytest.raises(LoopGuardError):
        guard.check_call(call("x"))


# Run caps

def test_max_steps_refuses_the_call_after_the_last_allowed_step():
    guard = LoopGuard(max_steps=3, mode="enforce")
    for i in range(3):
        assert guard.check_call(call("x", i * 60)).allowed
    decision = guard.check_call(call("x", 240))
    assert decision.blocking_trip.kind == LoopType.STEP_CAP
    guard.reset("x")                                   # a new run starts from zero
    assert guard.check_call(call("x", 300)).allowed


def test_max_cost_refuses_once_the_budget_is_spent():
    guard = LoopGuard(max_cost_usd=1.00, mode="enforce")
    assert guard.check_call(call("x", 0)).allowed
    guard.add_spend("x", 0.60)
    assert guard.check_call(call("x", 60)).allowed
    guard.add_spend("x", 0.45)
    decision = guard.check_call(call("x", 120))
    assert decision.blocking_trip.kind == LoopType.COST_CAP
    assert decision.blocking_trip.details["spent_usd"] == 1.05


def test_caps_are_off_by_default():
    guard = LoopGuard(mode="enforce")
    guard.add_spend("x", 1_000_000)
    for i in range(100):
        assert guard.check_call(call("x", i * 60)).allowed
