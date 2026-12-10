"""
loop_guard/demo.py - see the guard work in about ten seconds. No keys, no network, no waiting.

    python -m loop_guard demo        (or:  savi-loop-guard demo)

Three simulated agents run against the guard on a fake clock:
  healthy-reader  reads eight different files. Busy, but honest work: must never be flagged.
  stuck-searcher  runs the same search eight times. A real loop.
  runaway-burst   fires 25 calls in ten seconds, then tries again after the pause ends.
The same traffic is run twice: first in shadow mode (watch only), then enforcing.
"""
from datetime import datetime, timedelta, timezone

from loop_guard.detector import CallEvent, LoopGuard
from loop_guard.protect import fingerprint_args

START = datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)
# Median cost of one tool call in public Claude Code runs on Claude Opus 4.5, at list price.
# Method and source: evidence/README.md, "Cost per tool call".
COST_PER_CALL = 0.148
COST_PER_CALL_CACHED = 0.019   # the same calls if every input token were a cache hit
LOOP_SECONDS_PER_CALL = 4      # stuck-searcher's pace in this demo


def _traffic() -> "list[tuple[float, str, str, dict]]":
    """(seconds from start, agent, tool, arguments), in time order."""
    calls = []
    for i in range(8):
        calls.append((i * 3, "healthy-reader", "read_file", {"path": f"doc_{i}.txt"}))
    for i in range(8):
        calls.append((100 + i * 4, "stuck-searcher", "search_web", {"query": "AI news"}))
    for i in range(25):
        calls.append((300 + i * 0.4, "runaway-burst", "fetch_page", {"url": f"https://example.com/{i}"}))
    calls.append((440, "runaway-burst", "fetch_page", {"url": "https://example.com/after-pause"}))
    return sorted(calls, key=lambda c: c[0])


def _reply(tool: str, args: dict):
    """What each simulated tool returns. The stuck search gets the same answer every time."""
    if tool == "search_web":
        return {"hits": ["the same three pages"]}
    return f"{tool} result for {sorted(args.values())}"


def _run(mode: str):
    """Replay the traffic. Returns the guard and, per agent, a list of (call number, Decision)."""
    guard = LoopGuard(mode=mode)
    outcomes: dict = {}
    for n, (at, agent, tool, args) in enumerate(_traffic()):
        event = CallEvent(span_id=f"call-{n}", agent_id=agent, timestamp=START + timedelta(seconds=at),
                          tool_call=tool, args_hash=fingerprint_args(**args))
        decision = guard.check_call(event)
        if decision.allowed:                      # a refused call never ran, so it cost nothing
            guard.add_spend(agent, COST_PER_CALL)
            guard.record_result(agent, tool, _reply(tool, args), args_hash=event.args_hash)
        outcomes.setdefault(agent, []).append((len(outcomes.get(agent, [])) + 1, decision))
    return guard, outcomes


def _describe(agent: str, results: list, refused_word: str) -> str:
    refusals = [(n, d) for n, d in results if d.would_refuse]
    if not refusals:
        return f"  {agent:<16}{len(results):>3} calls   {refused_word}: 0   (no false alarms)"
    first_n, first = refusals[0]
    trip = next(t for t in first.trips if t.refuses_call)
    return (f"  {agent:<16}{len(results):>3} calls   {refused_word}: {len(refusals)}   "
            f"first at call {first_n}: {trip.summary}")


def _print_projection(outcomes: dict) -> None:
    would_refuse = sum(1 for results in outcomes.values() for _, d in results if d.would_refuse)
    per_hour = 3600 // LOOP_SECONDS_PER_CALL
    print("\nWhat that is in dollars (a projection, not a bill):\n"
          f"  Each call is priced at ${COST_PER_CALL:.3f}: the median cost of one tool call in 8,636 model turns\n"
          "  of public Claude Code runs on Claude Opus 4.5, at Anthropic's list price ($5 / $25 per million\n"
          f"  tokens, checked 10 Dec 2026). With every input token cached it would be ${COST_PER_CALL_CACHED:.3f}.\n"
          f"  The {would_refuse} calls the guard would refuse here: ${would_refuse * COST_PER_CALL:.2f}"
          f" (${would_refuse * COST_PER_CALL_CACHED:.2f} cached).\n"
          f"  A loop like stuck-searcher's, one call every {LOOP_SECONDS_PER_CALL} seconds, costs about"
          f" ${per_hour * COST_PER_CALL:,.0f} an hour\n"
          f"  (${per_hour * COST_PER_CALL_CACHED:,.0f} cached) until someone stops it.")


def run_demo() -> None:
    print("Loop Guard demo  (simulated time: no waiting, no network, no API keys)\n")

    print("STEP 1 - SHADOW mode (the default): the guard watches and reports, nothing is blocked")
    guard, outcomes = _run("shadow")
    for agent, results in outcomes.items():
        print(_describe(agent, results, "would block"))
    print("\n" + guard.report().text())
    _print_projection(outcomes)

    print("\n\nSTEP 2 - ENFORCE mode: the same traffic, now the guard refuses calls")
    guard, outcomes = _run("enforce")
    for agent, results in outcomes.items():
        print(_describe(agent, results, "blocked"))
    burst = outcomes["runaway-burst"]
    last_n, last = burst[-1]
    print(f"\n  The pause cleared by itself: runaway-burst's call {last_n}, 130 seconds later, "
          f"was {'allowed' if last.allowed else 'still blocked'}.")

    print("\nNext: put it round your own tool with one line, in shadow mode first:\n"
          "    guard = LoopGuard(mode='shadow')\n"
          "    @guard.protect(agent_id='my-agent')\n"
          "    def my_tool(...): ...")
