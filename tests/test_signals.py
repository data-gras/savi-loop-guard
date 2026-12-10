"""Record-only signals (they flag, they never refuse a call): cycles, recursion, ping-pong, hammering, spike score."""
from loop_guard import LoopGuard, LoopType
from tests.helpers import call


def kinds(decision):
    return [t.kind for t in decision.trips]


# Circular tool use

def test_a_cycle_of_two_tools_repeated_three_times_is_flagged():
    guard = LoopGuard(mode="enforce")
    decisions = [guard.check_call(call("a", i * 10, tool=("search_web" if i % 2 == 0 else "read_page")))
                 for i in range(6)]
    assert LoopType.CIRCULAR_CALLS not in kinds(decisions[4])          # five calls: not yet
    assert LoopType.CIRCULAR_CALLS in kinds(decisions[5])              # six calls: search, read x3
    assert decisions[5].allowed                                        # a signal never refuses


def test_varied_tool_use_is_not_a_cycle():
    guard = LoopGuard()
    tools = ["search_web", "read_page", "write_note", "send_email", "search_web", "read_page"]
    for i, tool in enumerate(tools):
        assert LoopType.CIRCULAR_CALLS not in kinds(guard.check_call(call("a", i * 10, tool=tool)))


# Call-chain signals

def test_an_agent_nested_deep_inside_its_own_calls_is_flagged_as_recursion():
    guard = LoopGuard(max_recursion_depth=5)
    parent, decision = None, None
    for i in range(7):
        event = call("a", i * 10, parent=parent, span=f"s{i}")
        decision = guard.check_call(event)
        if i == 4:
            assert LoopType.RECURSIVE_CALLS not in kinds(decision)     # 4 ancestors: fine
        if i == 5:
            assert LoopType.RECURSIVE_CALLS in kinds(decision)         # 5 ancestors: flagged
        parent = event.span_id
    assert decision.allowed


def test_agents_calling_each_other_are_flagged_as_ping_pong():
    guard = LoopGuard()
    first = call("agent-a", 0, span="s1")
    second = call("agent-b", 10, parent="s1", span="s2")
    third = call("agent-a", 20, parent="s2", span="s3")
    guard.check_call(first)
    assert LoopType.AGENTS_PING_PONG not in kinds(guard.check_call(second))
    decision = guard.check_call(third)
    trip = next(t for t in decision.trips if t.kind == LoopType.AGENTS_PING_PONG)
    assert trip.details["path"] == ["agent-a", "agent-b", "agent-a"]
    assert decision.allowed


def test_a_plain_delegation_chain_is_not_ping_pong():
    guard = LoopGuard()
    guard.check_call(call("planner", 0, span="s1"))
    guard.check_call(call("researcher", 10, parent="s1", span="s2"))
    assert kinds(guard.check_call(call("writer", 20, parent="s2", span="s3"))) == []


def test_a_malformed_trace_that_points_at_itself_does_not_hang():
    guard = LoopGuard()
    guard.check_call(call("a", 0, parent="s1", span="s1"))             # its own parent
    guard.check_call(call("a", 10, parent="s1", span="s2"))


# Tool hammering

def test_one_tool_called_in_bulk_with_changing_arguments_is_flagged_but_never_refused():
    guard = LoopGuard(tool_hammer_limit=5, mode="enforce")
    decisions = [guard.check_call(call("a", i * 10, tool="fetch_page", args={"url": f"/p{i}"})) for i in range(7)]
    assert LoopType.TOOL_HAMMERING not in kinds(decisions[4])
    assert LoopType.TOOL_HAMMERING in kinds(decisions[5])
    assert all(d.allowed for d in decisions)


# Spike score

def _warm_up_then_spike(guard, spike_calls=30):
    """Six quiet windows of 6 calls each build the baseline, then one window of `spike_calls`."""
    for window in range(6):
        for i in range(6):
            guard.check_call(call("a", window * 30 + i))
    spike = []
    for i in range(spike_calls):
        spike.append(guard.check_call(call("a", 180 + i * 0.5)))
        guard.add_spend("a", 0.01, tokens_out=100)
    return spike


def test_a_call_rate_far_above_the_agents_own_normal_raises_a_spike_score():
    guard = LoopGuard(velocity_call_limit=10_000, mode="enforce")
    spike = _warm_up_then_spike(guard)
    flagged = [t for d in spike for t in d.trips if t.kind == LoopType.SPIKE_SCORE]
    assert flagged, "expected a spike score"
    assert flagged[0].details["score"] >= 4
    assert flagged[0].details["baseline_calls"] == 6
    assert flagged[0].details["projected_24h_usd"] is not None          # the 24-hour spend projection
    assert all(d.allowed for d in spike)                                # shadow by default: never refuses


def test_normal_steady_traffic_never_raises_a_spike_score():
    guard = LoopGuard(velocity_call_limit=10_000)
    for window in range(12):
        for i in range(6):
            assert LoopType.SPIKE_SCORE not in kinds(guard.check_call(call("a", window * 30 + i)))


def test_spike_score_can_pause_the_agent_when_the_team_opts_in():
    guard = LoopGuard(velocity_call_limit=10_000, mode="enforce", score_action="pause")
    spike = _warm_up_then_spike(guard)
    assert any(not d.allowed for d in spike)
    followup = guard.check_call(call("a", 200))
    assert followup.blocking_trip.kind == LoopType.PAUSED


# Log noise: a runaway agent must not flood the logs

def test_a_sustained_spike_is_logged_once_but_counted_every_time(caplog, tmp_path):
    log = tmp_path / "audit.jsonl"
    guard = LoopGuard(velocity_call_limit=10_000, audit_path=str(log))
    with caplog.at_level("WARNING", logger="loop_guard"):
        _warm_up_then_spike(guard, spike_calls=30)

    said = [r for r in caplog.records if "usual rate" in r.getMessage()]
    assert len(said) == 1                                                   # one line, not one per call
    assert len(log.read_text().splitlines()) == 1                           # and one audit line
    assert guard.report().agents["a"].reasons["spike_score"] > 1            # but the report keeps the full count


def test_the_same_rule_is_noted_again_after_the_cooldown(caplog):
    guard = LoopGuard(velocity_call_limit=5, alert_cooldown_seconds=60)
    with caplog.at_level("WARNING", logger="loop_guard"):
        for i in range(6):
            guard.check_call(call("x", i, tool=f"t{i}"))                   # trips at t=5
        for i in range(6):
            guard.check_call(call("x", 500 + i, tool=f"u{i}"))             # trips again, long after the cooldown
    assert len([r for r in caplog.records if "calls in" in r.getMessage()]) == 2


def test_different_agents_are_noted_separately(caplog):
    guard = LoopGuard(velocity_call_limit=5)
    with caplog.at_level("WARNING", logger="loop_guard"):
        for agent in ("a", "b"):
            for i in range(6):
                guard.check_call(call(agent, i, tool=f"t{i}"))
    assert len([r for r in caplog.records if "calls in" in r.getMessage()]) == 2
