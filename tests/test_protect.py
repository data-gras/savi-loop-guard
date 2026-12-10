"""The @guard.protect decorator: sync and async, shadow and enforce, arguments, costs."""
import asyncio
import itertools
from datetime import timedelta

import pytest

from loop_guard import LoopDetected, LoopGuard, LoopType, fingerprint_args
from tests.helpers import BASE


def ticking_clock(step_seconds=1.0):
    """A fake clock that moves forward `step_seconds` every time it is read."""
    ticks = itertools.count()
    return lambda: BASE + timedelta(seconds=next(ticks) * step_seconds)


def test_fingerprint_is_stable_and_sensitive_to_arguments():
    assert fingerprint_args("a", x=1) == fingerprint_args("a", x=1)
    assert fingerprint_args("a", x=1) != fingerprint_args("a", x=2)
    assert fingerprint_args(x=1, y=2) == fingerprint_args(y=2, x=1)        # keyword order does not matter
    assert fingerprint_args(object) is not None                            # unserialisable values do not crash


def test_decorated_function_behaves_normally_when_nothing_is_wrong():
    guard = LoopGuard(clock=ticking_clock())

    @guard.protect(agent_id="bot")
    def add(a, b=0):
        """adds"""
        return a + b

    assert add(2, b=3) == 5
    assert add.__name__ == "add" and add.__doc__ == "adds"                 # functools.wraps keeps identity


def test_shadow_mode_never_stops_the_function_but_reports_it():
    guard = LoopGuard(clock=ticking_clock())
    calls = []

    @guard.protect(agent_id="bot")
    def search(query):
        calls.append(query)

    for _ in range(10):
        search("AI news")
    assert len(calls) == 10                                                 # every call ran
    assert guard.report().agents["bot"].would_refuse == 5                   # calls 6-10 would have been refused


def test_enforce_mode_raises_before_the_function_runs():
    guard = LoopGuard(mode="enforce", clock=ticking_clock())
    calls = []

    @guard.protect(agent_id="bot")
    def search(query):
        calls.append(query)

    for _ in range(5):
        search("AI news")
    with pytest.raises(LoopDetected) as caught:
        search("AI news")
    assert caught.value.loop_type == "structural_loop"
    assert len(calls) == 5                                                  # the sixth never ran


def test_different_arguments_are_not_a_loop():
    guard = LoopGuard(mode="enforce", clock=ticking_clock())

    @guard.protect(agent_id="bot")
    def read_file(path):
        return path

    for i in range(15):
        read_file(f"doc{i}.txt")


def test_async_functions_are_supported():
    guard = LoopGuard(mode="enforce", clock=ticking_clock())

    @guard.protect(agent_id="bot")
    async def fetch(url):
        await asyncio.sleep(0)
        return url

    async def run():
        results = [await fetch("https://example.com") for _ in range(5)]
        with pytest.raises(LoopDetected):
            await fetch("https://example.com")
        return results

    assert asyncio.run(run()) == ["https://example.com"] * 5


def test_tool_name_can_be_overridden():
    guard = LoopGuard(mode="enforce", clock=ticking_clock())

    @guard.protect(agent_id="bot", tool="web_search")
    def anything(q):
        return q

    for _ in range(5):
        anything("x")
    with pytest.raises(LoopDetected) as caught:
        anything("x")
    assert caught.value.details["tool_call"] == "web_search"


def test_cost_of_feeds_the_cost_cap_and_the_report():
    guard = LoopGuard(mode="enforce", max_cost_usd=0.10, clock=ticking_clock())

    @guard.protect(agent_id="bot", cost_of=lambda result: result["cost"])
    def llm(prompt):
        return {"cost": 0.06}

    llm("one")
    llm("two")                                            # spend is now 0.12, over the 0.10 cap
    with pytest.raises(LoopDetected) as caught:
        llm("three")
    assert caught.value.loop_type == LoopType.COST_CAP.value
    assert guard.report().agents["bot"].spent_usd == pytest.approx(0.12)


def test_cost_of_may_also_return_output_tokens():
    guard = LoopGuard(clock=ticking_clock())

    @guard.protect(agent_id="bot", cost_of=lambda r: (0.01, 250))
    def llm(prompt):
        return "ok"

    llm("hi")
    assert guard._states["bot"].score.output_tokens == 250


def test_a_broken_cost_reader_never_breaks_the_function():
    guard = LoopGuard(clock=ticking_clock())

    @guard.protect(agent_id="bot", cost_of=lambda r: 1 / 0)
    def llm(prompt):
        return "ok"

    assert llm("hi") == "ok"


def test_exceptions_from_the_function_itself_pass_through_untouched():
    guard = LoopGuard(clock=ticking_clock())

    @guard.protect(agent_id="bot")
    def flaky():
        raise KeyError("boom")

    with pytest.raises(KeyError):
        flaky()


def test_a_refused_call_explains_itself_in_plain_words():
    guard = LoopGuard(mode="enforce", clock=ticking_clock())

    @guard.protect(agent_id="bot")
    def search(q):
        return q

    for _ in range(5):
        search("x")
    with pytest.raises(LoopDetected) as caught:
        search("x")
    message = str(caught.value)
    assert message.startswith("Loop detected (structural_loop): agent 'bot' called 'search'")
    assert "LoopType" not in message                                       # no enum repr in a message people read
    assert caught.value.summary and caught.value.loop_type == "structural_loop"


def test_loop_detected_still_works_without_a_summary_for_older_callers():
    from loop_guard import LoopDetected as Err
    error = Err("velocity_loop", {"type": "velocity_loop", "call_count": 21})
    assert "call_count" in str(error) and "'type'" not in str(error)
