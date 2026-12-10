"""
Calls with no arguments, and repeats that make no progress (decided 10 Dec 2026, from public agent traces).

  - Same tool, same arguments, more than 5 times an hour: refused, unless its results are still changing.
  - No arguments given: the guard warns above 10 calls an hour but does not refuse
    (preset="strict" refuses above 5, as 0.1.0 did).
  - A tool that keeps returning the same result is flagged (a signal unless same_result_action="refuse").
Every test runs on a fake clock, so the hour-long loops take no time.
"""
import json
import logging

import pytest

from loop_guard import LoopDetected, LoopGuard, LoopType
from loop_guard.agent_state import MAX_TRACKED_CALLS
from loop_guard.replay import run_replay
from tests.helpers import call
from tests.test_protect import ticking_clock


def _kinds(decision):
    return {t.kind for t in decision.trips}


# Calls with no arguments

def test_without_arguments_the_guard_warns_above_10_but_never_refuses():
    guard = LoopGuard(mode="enforce")
    decisions = [guard.check_call(call("bot", i * 240, tool="check_status")) for i in range(40)]  # an even beat
    assert all(d.allowed for d in decisions)
    assert all(not d.trips for d in decisions[:10])
    assert all(_kinds(d) == {LoopType.NAME_ONLY_REPEATS} for d in decisions[10:])


def test_strict_preset_refuses_a_tool_called_over_5_times_without_arguments():
    guard = LoopGuard(preset="strict")
    for i in range(5):
        guard.check_before_call(call("bot", i * 10, tool="search"))
    with pytest.raises(LoopDetected) as caught:
        guard.check_before_call(call("bot", 50, tool="search"))
    assert caught.value.loop_type == "structural_loop"
    assert caught.value.details["name_only"] is True


def test_a_custom_name_only_limit_warns_at_half_of_it():
    assert LoopGuard().limits.name_only_call_limit is None
    assert LoopGuard(name_only_call_limit=8).limits.name_only_warn_limit == 4
    assert LoopGuard(preset="strict").limits.name_only_warn_limit is None
    assert LoopGuard(preset="strict", name_only_call_limit=12).limits.name_only_call_limit == 12


def test_bad_settings_are_refused_with_a_plain_message():
    with pytest.raises(ValueError, match="preset"):
        LoopGuard(preset="paranoid")
    with pytest.raises(ValueError, match="name_only_warn_limit"):
        LoopGuard(name_only_call_limit=10, name_only_warn_limit=10)
    with pytest.raises(ValueError, match="name_only_call_limit"):
        LoopGuard(name_only_call_limit=0)
    with pytest.raises(ValueError, match="same_result_action"):
        LoopGuard(same_result_action="block")


def test_one_warning_explains_counting_by_name(caplog):
    caplog.set_level(logging.WARNING, logger="loop_guard")
    guard = LoopGuard(mode="enforce")
    for i in range(3):
        guard.check_call(call("bot", i * 10, tool="search"))
    notes = [r for r in caplog.records if "no args_hash" in r.getMessage()]
    assert len(notes) == 1 and "will not refuse" in notes[0].getMessage()


# Same arguments: refused only while the results are not changing

def _protected(guard, replies):
    replies = iter(replies)

    @guard.protect(agent_id="bot")
    def job_status(job_id):
        return next(replies)
    return job_status


def test_polling_with_changing_results_is_not_refused():
    guard = LoopGuard(mode="enforce", clock=ticking_clock(30))
    job_status = _protected(guard, [{"done": f"{p}%"} for p in range(0, 100, 5)])
    for _ in range(20):
        job_status("job-7")   # same arguments every time, a new answer every time
    reasons = guard.report().agents["bot"].reasons
    assert "structural_loop" not in reasons and reasons["repeats_with_new_results"] >= 1


def test_once_the_results_stop_changing_the_repeat_is_refused():
    guard = LoopGuard(mode="enforce", clock=ticking_clock(30))
    job_status = _protected(guard, ["10%", "20%", "30%"] + ["stuck at 40%"] * 20)
    calls = 0
    with pytest.raises(LoopDetected) as caught:
        for _ in range(23):
            job_status("job-7")
            calls += 1
    assert calls == 8   # 3 changing answers, then 5 identical ones; the 9th call is refused
    assert caught.value.loop_type == "structural_loop"
    assert caught.value.details["results"] == "unchanged"


def test_with_no_results_recorded_a_repeat_is_refused_at_call_6():
    guard = LoopGuard()
    for i in range(5):
        guard.check_before_call(call("bot", i * 240, tool="check_status", args={"id": 7}))
    with pytest.raises(LoopDetected) as caught:
        guard.check_before_call(call("bot", 5 * 240, tool="check_status", args={"id": 7}))
    assert caught.value.details["results"] == "not recorded"


def test_with_result_checks_off_a_repeat_is_refused_at_call_6_whatever_it_returns():
    guard = LoopGuard(mode="enforce", same_result_limit=None, clock=ticking_clock(30))
    job_status = _protected(guard, [f"{p}%" for p in range(10)])
    for _ in range(5):
        job_status("job-7")
    with pytest.raises(LoopDetected):
        job_status("job-7")


def test_result_memory_is_bounded_with_the_calls_it_belongs_to():
    guard = LoopGuard(velocity_call_limit=10_000, tool_hammer_limit=10 ** 9)
    for i in range(MAX_TRACKED_CALLS + 50):
        event = call("bot", i, tool="read_file", args={"path": f"f{i}"})
        guard.check_call(event)
        guard.record_result("bot", "read_file", f"text {i}", args_hash=event.args_hash)
    for i in range(50):   # results for calls the guard never saw are not kept
        guard.record_result("bot", "read_file", f"text {i}", args_hash=f"never-called-{i}")
    state = guard._states["bot"]
    assert len(state.call_results) == len(state.repeats) == MAX_TRACKED_CALLS


def test_replay_lets_a_changing_poll_through_and_refuses_a_stuck_one():
    def lines(agent, results):
        return [json.dumps({"agent_id": agent, "tool": "job_status", "timestamp": 1767258000 + i * 40,
                            "args": {"id": 7}, "result": r}) for i, r in enumerate(results)]
    trace = lines("poller", [f"{p}%" for p in range(0, 100, 10)]) + lines("stuck", ["40%"] * 10)
    reasons = {a: s.reasons for a, s in run_replay(trace, LoopGuard()).report.agents.items()}
    assert "structural_loop" not in reasons["poller"]
    assert "structural_loop" in reasons["stuck"]


# Same result again and again

def _protected_search(guard, reply):
    @guard.protect(agent_id="bot")
    def search(query):
        return reply
    return search


def test_the_same_result_again_and_again_is_flagged_but_not_refused_by_default():
    guard = LoopGuard(mode="enforce", clock=ticking_clock(30))
    search = _protected_search(guard, {"hits": ["same page"]})
    for i in range(8):
        search(f"query at {i}")   # the arguments change every time, so the same-arguments rule never fires
    assert guard.report().agents["bot"].reasons["same_result"] >= 1


def test_the_same_result_can_be_set_to_refuse():
    guard = LoopGuard(mode="enforce", same_result_action="refuse", clock=ticking_clock(30))
    search = _protected_search(guard, {"hits": ["same page"]})
    for i in range(5):
        search(f"query at {i}")
    with pytest.raises(LoopDetected) as caught:
        search("query at 5")
    assert caught.value.loop_type == "same_result"
    assert caught.value.details["in_a_row"] == 5


def test_empty_results_are_ignored_because_honest_tools_return_them_all_the_time():
    guard = LoopGuard(mode="enforce", same_result_action="refuse", clock=ticking_clock(30))
    for empty in (None, True, "", [], {}):
        write = _protected_search(guard, empty)
        for i in range(8):
            write(f"file {i}")
    assert "same_result" not in guard.report().agents["bot"].reasons


def test_a_changing_result_resets_the_count():
    guard = LoopGuard(mode="enforce", same_result_action="refuse", clock=ticking_clock(30))
    replies = iter(["a", "a", "a", "a", "b", "b", "b", "b"])

    @guard.protect(agent_id="bot")
    def search(query):
        return next(replies)

    for i in range(8):
        search(f"q{i}")


def test_switching_the_same_result_rule_off_skips_hashing_results():
    guard = LoopGuard(same_result_limit=None)

    class Unreadable:
        def __len__(self):
            raise AssertionError("the result should not even be looked at")

    guard.record_result("bot", "search", Unreadable())


def test_replay_reads_results_from_the_trace():
    lines = [json.dumps({"agent_id": "bot", "tool": "search", "timestamp": 1767258000 + i * 37 + (i % 3) * 11,
                         "args": {"q": f"try {i}"}, "result": {"hits": ["same page"]}}) for i in range(8)]
    result = run_replay(lines, LoopGuard())
    assert "same_result" in result.report.agents["bot"].reasons
