"""
Regression tests for the three problems found in v0.1.0. Each test is named after the behaviour
we want, so a failure reads like a sentence.

  1. The guard never forgave: a burst or repeat kept blocking the agent for hours.
  2. It could not tell a loop from honest work: same tool, different arguments, was blocked.
  3. It got slower the longer an agent ran: every check re-scanned all history.
"""
import logging
import threading
import time

import pytest

from loop_guard import LoopDetected, LoopGuard
from tests.helpers import call


# Problem 1: the guard never forgave

def _burst(guard, agent="x", calls=6):
    """Fire `calls` calls one second apart; return the LoopDetected from the last one, if any."""
    error = None
    for i in range(calls):
        try:
            guard.check_before_call(call(agent, i, tool=f"tool_{i}"))
        except LoopDetected as e:
            error = e
    return error


def test_burst_is_not_held_against_the_agent_hours_later():
    guard = LoopGuard(velocity_call_limit=5)
    assert _burst(guard).loop_type == "velocity_loop"
    guard.check_before_call(call("x", 3 * 3600, tool="other"))  # three hours later: no exception


def test_agent_is_paused_for_pause_seconds_then_released_automatically():
    guard = LoopGuard(velocity_call_limit=5, pause_seconds=120)
    _burst(guard)  # the trip happens at t=5, so the pause lasts until t=125

    with pytest.raises(LoopDetected) as paused:
        guard.check_before_call(call("x", 124, tool="other"))
    assert paused.value.loop_type == "agent_paused"

    guard.check_before_call(call("x", 125, tool="other"))  # pause is over: allowed


def test_calls_made_while_paused_do_not_extend_the_pause():
    guard = LoopGuard(velocity_call_limit=5, pause_seconds=120)
    _burst(guard)
    for t in range(10, 120, 10):  # the agent keeps knocking during the pause
        with pytest.raises(LoopDetected):
            guard.check_before_call(call("x", t, tool="other"))
    guard.check_before_call(call("x", 125, tool="other"))  # still released on time


def test_a_repeat_trip_on_one_tool_does_not_block_a_different_tool():
    guard = LoopGuard()
    for i in range(5):
        guard.check_before_call(call("a", i * 60, tool="search_web", args={"q": "same"}))
    with pytest.raises(LoopDetected) as repeated:
        guard.check_before_call(call("a", 300, tool="search_web", args={"q": "same"}))
    assert repeated.value.loop_type == "structural_loop"

    guard.check_before_call(call("a", 360, tool="send_email", args={"to": "me"}))  # different tool: fine


def test_old_repeats_are_forgotten_after_the_repeat_window():
    guard = LoopGuard(repeat_window_seconds=3600)
    for i in range(5):
        guard.check_before_call(call("a", i * 60, tool="search_web", args={"q": "same"}))
    guard.check_before_call(call("a", 2 * 3600, tool="search_web", args={"q": "same"}))  # two hours later


def test_reset_starts_a_fresh_run():
    guard = LoopGuard(velocity_call_limit=5)
    _burst(guard)
    guard.reset("x")
    guard.check_before_call(call("x", 6, tool="other"))  # no pause, no memory of the burst


# Problem 2: telling a loop from honest work

def test_same_tool_with_different_arguments_is_not_a_loop():
    guard = LoopGuard()
    for i in range(30):  # thirty different files, slowly: busy, not stuck
        guard.check_before_call(call("reader", i * 10, tool="read_file", args={"path": f"f{i}.txt"}))


def test_same_tool_with_same_arguments_is_a_loop():
    guard = LoopGuard()
    for i in range(5):
        guard.check_before_call(call("a", i * 10, tool="search_web", args={"q": "AI news"}))
    with pytest.raises(LoopDetected) as caught:
        guard.check_before_call(call("a", 50, tool="search_web", args={"q": "AI news"}))
    assert caught.value.loop_type == "structural_loop"
    assert caught.value.details["call_count"] == 6


def test_without_arguments_repeats_are_counted_by_tool_name():
    """If the caller gives no arguments we cannot tell calls apart, so we count by name (documented).
    Only the strict preset refuses on that count; the default only warns."""
    guard = LoopGuard(preset="strict")
    for i in range(5):
        guard.check_before_call(call("a", i * 10, tool="search_web"))
    with pytest.raises(LoopDetected):
        guard.check_before_call(call("a", 50, tool="search_web"))


def test_renamed_tool_variants_still_count_as_one_tool():
    guard = LoopGuard()
    names = ["search_web", "searchWeb", "search-web", "search_web_v2", "search.web"]
    for i, name in enumerate(names):
        guard.check_before_call(call("a", i * 10, tool=name, args={"q": "same"}))
    with pytest.raises(LoopDetected) as caught:
        guard.check_before_call(call("a", 60, tool="search_web_v3", args={"q": "same"}))
    assert len(caught.value.details["tool_variants"]) >= 3


# Problem 3: cost must not grow with history

def test_memory_stays_bounded_however_many_calls_are_made():
    guard = LoopGuard(velocity_call_limit=10_000, tool_hammer_limit=10 ** 9, max_history=1000)
    for i in range(5000):
        guard.check_before_call(call("a", i, tool="read_file", args={"path": f"f{i}"}))

    state = guard._states["a"]
    assert len(guard._events) <= 1000          # remembered calls for the passive check()
    assert len(state.repeats) <= 1000          # distinct (tool, arguments) pairs
    assert len(state.recent_calls) <= 31       # only the last 30-second window


def test_inventing_endless_tool_names_cannot_grow_memory():
    guard = LoopGuard(velocity_call_limit=10_000)
    for i in range(1000):
        guard.check_call(call("a", i, tool=f"tool_{i}_{'x' * (i % 7)}", args={"i": i}))
    assert len(guard._states["a"].seen_tools) <= 200


def test_five_thousand_checks_are_fast():
    """A loose speed guard: v0.1 slowed to milliseconds per check as history grew; this must not."""
    guard = LoopGuard(velocity_call_limit=10_000, tool_hammer_limit=10 ** 9)
    start = time.perf_counter()
    for i in range(5000):
        guard.check_before_call(call("a", i, tool="read_file", args={"path": f"f{i}"}))
    assert time.perf_counter() - start < 2.0


# Found in the 10 Dec 2026 review

def test_shadow_mode_notice_is_a_warning_so_default_logging_shows_it(caplog):
    caplog.set_level(logging.WARNING, logger="loop_guard")   # Python's default: INFO and below are hidden
    LoopGuard(mode="shadow")
    assert any("SHADOW mode" in r.getMessage() and r.levelno == logging.WARNING for r in caplog.records)


def test_enforce_mode_prints_no_shadow_notice(caplog):
    caplog.set_level(logging.WARNING, logger="loop_guard")
    LoopGuard(mode="enforce")
    assert not any("SHADOW mode" in r.getMessage() for r in caplog.records)


def test_check_waits_for_the_lock_so_another_thread_cannot_change_history_mid_read():
    guard = LoopGuard()
    guard.record(call("x", 0, tool="search"))
    finished = threading.Event()
    with guard._lock:   # stand in for a record() running on another thread
        reader = threading.Thread(target=lambda: (guard.check(), finished.set()))
        reader.start()
        assert not finished.wait(0.2), "check() read the history while another thread held the lock"
    reader.join(timeout=5)
    assert finished.is_set()
