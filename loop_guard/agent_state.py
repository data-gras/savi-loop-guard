"""
loop_guard/agent_state.py - what the guard remembers about one agent, and the live checks that use it.

Two ground rules keep this file easy to reason about:

1. Everything is bounded. Old entries fall out as time passes, so memory stays small
   however long an agent runs.
2. Time comes from each event's own timestamp, never the wall clock. That makes every
   rule deterministic: you can replay a recorded trace and get the same answer.

Each check is its own small method that returns a list of Trips (usually empty).
"""
from collections import OrderedDict, deque
from datetime import datetime, timedelta
from typing import Optional

from loop_guard.decisions import LoopType, Trip, make_trip
from loop_guard.limits import Limits
from loop_guard.tool_names import _canonical_tool

MAX_TRACKED_CALLS = 1_000   # distinct (tool, arguments) pairs remembered per agent
MAX_TRACKED_TOOLS = 200     # distinct tool names per agent; past this, new names are not tracked
RECENT_TOOLS = 12           # how many recent tool names the cycle check looks at


def _extend_streak(streaks: dict, key, result_hash: str) -> None:
    """Count identical results in a row: one more if this matches the last, else start again at 1."""
    streak = streaks.get(key)
    if streak and streak[0] == result_hash:
        streak[1] += 1
    else:
        streaks[key] = [result_hash, 1]


def _forget_older_than(times: deque, now: datetime, seconds: float) -> None:
    """Drop timestamps that fell out of the window. The oldest sit on the left."""
    while times and (now - times[0]).total_seconds() > seconds:
        times.popleft()


class ScoreTracker:
    """Learns what 'normal' looks like for one agent, then flags a window far above it.

    Time is cut into back-to-back windows. When a window closes, its call count and
    output size nudge a running average (the baseline). The score is how many times
    bigger the current window is than that baseline. Shadow by default.
    """

    WARMUP_WINDOWS = 5   # closed windows needed before a baseline is trusted
    MIN_CALLS = 5        # ignore windows too small to mean anything
    SMOOTHING = 0.2      # weight of the newest window in the running average

    def __init__(self) -> None:
        self.start: Optional[datetime] = None
        self.calls = 0
        self.output_tokens = 0
        self.cost_usd = 0.0
        self.last_closed_cost_usd = 0.0
        self.closed_windows = 0
        self.base_calls: Optional[float] = None
        self.base_output: Optional[float] = None

    def add_call(self, now: datetime, window_seconds: float) -> None:
        if self.start is None:
            self.start = now
        elif (now - self.start).total_seconds() >= window_seconds:
            self._close_window()
            self.start = now
        self.calls += 1

    def add_spend(self, cost_usd: float, output_tokens: int) -> None:
        self.cost_usd += cost_usd
        self.output_tokens += output_tokens

    def _close_window(self) -> None:
        if self.calls:  # quiet windows are skipped so they cannot drag the baseline to zero
            self.base_calls = self._blend(self.base_calls, self.calls)
            self.base_output = self._blend(self.base_output, self.output_tokens)
            self.closed_windows += 1
        self.last_closed_cost_usd = self.cost_usd
        self.calls = 0
        self.output_tokens = 0
        self.cost_usd = 0.0

    def _blend(self, baseline: Optional[float], newest: float) -> float:
        if baseline is None:
            return float(newest)
        return (1 - self.SMOOTHING) * baseline + self.SMOOTHING * newest

    def projected_24h_usd(self, window_seconds: float) -> Optional[float]:
        """Spend over the next 24h if the latest window's rate continued. None if no cost was reported."""
        cost = self.cost_usd or self.last_closed_cost_usd
        return round(cost / window_seconds * 86_400, 2) if cost else None

    def score(self, multiplier: float, window_seconds: float) -> Optional[dict]:
        """Details of a spike, or None when things look normal."""
        if self.closed_windows < self.WARMUP_WINDOWS or self.calls < self.MIN_CALLS:
            return None
        call_ratio = self.calls / self.base_calls if self.base_calls else 0.0
        output_ratio = self.output_tokens / self.base_output if self.base_output else 0.0
        score = max(call_ratio, output_ratio)
        if score < multiplier:
            return None
        return {
            "score": round(score, 1),
            "window_calls": self.calls,
            "baseline_calls": round(self.base_calls, 1),
            "window_output_tokens": self.output_tokens,
            "baseline_output_tokens": round(self.base_output or 0, 1),
            "projected_24h_usd": self.projected_24h_usd(window_seconds),
        }


class AgentState:
    def __init__(self, agent_id: str) -> None:
        self.agent_id = agent_id
        self.paused_until: Optional[datetime] = None
        self.recent_calls: deque = deque()          # timestamps inside the rate window
        self.seen_tools: dict = {}                  # fuzzy-name registry: canonical name -> tokens
        self.variants: dict = {}                    # canonical name -> every spelling actually used
        self.repeats: OrderedDict = OrderedDict()   # (tool, arguments) -> timestamps of that exact call
        self.tool_calls: dict = {}                  # tool -> timestamps, whatever the arguments
        self.recent_tools: deque = deque(maxlen=RECENT_TOOLS)
        self.result_streaks: dict = {}              # tool -> [hash of its latest result, how many in a row]
        self.call_results: dict = {}                # (tool, arguments) -> the same, for each pair in self.repeats
        self.steps = 0
        self.spent_usd = 0.0
        self.score = ScoreTracker()

    # The one entry point

    def judge(self, event, limits: Limits, enforce: bool) -> "list[Trip]":
        """Run every live check for this call and return the flags raised (usually none)."""
        now = event.timestamp

        paused = self._check_pause(now, enforce)
        if paused:
            return [paused]  # a paused call is refused outright and is not counted

        trips = []
        trips += self._check_rate(now, limits, enforce)
        trips += self._check_repeats(event, now, limits, enforce)
        trips += self._check_caps(limits, enforce)
        trips += self._check_cycle(enforce)
        trips += self._check_score(now, limits, enforce)
        return trips

    def record_result(self, tool_name: str, result_hash: str, limits: Limits,
                      args_hash: Optional[str] = None) -> None:
        """Note what a tool returned, so the next call to it can be flagged if nothing is changing."""
        if len(self.seen_tools) >= MAX_TRACKED_TOOLS and tool_name not in self.seen_tools:
            return
        tool = _canonical_tool(tool_name, self.seen_tools, limits.tool_fuzzy_similarity_threshold)
        _extend_streak(self.result_streaks, tool, result_hash)
        key = (tool, args_hash)
        if args_hash is not None and key in self.repeats:   # bounded: only pairs the repeat rule still tracks
            _extend_streak(self.call_results, key, result_hash)

    def add_spend(self, cost_usd: float, output_tokens: int) -> None:
        self.spent_usd += cost_usd
        self.score.add_spend(cost_usd, output_tokens)

    # Individual checks

    def _check_pause(self, now: datetime, enforce: bool) -> Optional[Trip]:
        """While paused, every call is refused. When the pause ends the agent gets a clean slate."""
        if self.paused_until is None:
            return None
        if now >= self.paused_until:
            self.paused_until = None
            self.recent_calls.clear()
            return None
        remaining = (self.paused_until - now).total_seconds()
        return make_trip(
            LoopType.PAUSED, self.agent_id,
            f"agent '{self.agent_id}' is paused for {remaining:.0f} more seconds after a call-rate trip",
            enforce, seconds_remaining=round(remaining, 1),
        )

    def _check_rate(self, now: datetime, limits: Limits, enforce: bool) -> "list[Trip]":
        """Too many calls inside the window: refuse this call and pause the agent."""
        _forget_older_than(self.recent_calls, now, limits.velocity_window_seconds)
        self.recent_calls.append(now)
        if len(self.recent_calls) <= limits.velocity_call_limit:
            return []

        self.paused_until = now + timedelta(seconds=limits.pause_seconds)
        elapsed = (now - self.recent_calls[0]).total_seconds()
        return [make_trip(
            LoopType.VELOCITY, self.agent_id,
            f"agent '{self.agent_id}' made {len(self.recent_calls)} calls in {elapsed:.0f}s "
            f"(limit {limits.velocity_call_limit} per {limits.velocity_window_seconds:.0f}s); "
            f"paused for {limits.pause_seconds:.0f}s",
            enforce, elapsed_s=elapsed, call_count=len(self.recent_calls), pause_seconds=limits.pause_seconds,
        )]

    def _check_repeats(self, event, now: datetime, limits: Limits, enforce: bool) -> "list[Trip]":
        """Same tool + same arguments again and again (a loop), or one tool hammered with changing arguments."""
        if not event.tool_call:
            return []
        if len(self.seen_tools) >= MAX_TRACKED_TOOLS and event.tool_call not in self.seen_tools:
            # An agent using hundreds of different tool names is not stuck on one of them, and
            # tracking them all would grow memory without bound (e.g. tool names that embed ids).
            return []
        tool = _canonical_tool(event.tool_call, self.seen_tools, limits.tool_fuzzy_similarity_threshold)
        self.variants.setdefault(tool, set()).add(event.tool_call)
        self.recent_tools.append(tool)
        trips = []

        # Same tool AND same arguments. With no arguments given this is a count by tool name, which
        # cannot tell a loop from honest work, so it only warns unless preset="strict" sets a limit.
        key = (tool, event.args_hash)
        times = self.repeats.setdefault(key, deque())
        self.repeats.move_to_end(key)
        if len(self.repeats) > MAX_TRACKED_CALLS:
            old_key, _ = self.repeats.popitem(last=False)  # forget the least recently used pair
            self.call_results.pop(old_key, None)
        _forget_older_than(times, now, limits.repeat_window_seconds)
        times.append(now)
        if event.args_hash is not None:
            trips += self._check_same_call(tool, key, len(times), limits, enforce)
        else:
            trips += self._check_name_only(tool, len(times), limits, enforce)

        trips += self._check_same_result(tool, limits, enforce)

        # Same tool, changing arguments: normal for a while, suspicious in bulk. Signal only.
        if event.args_hash is not None:
            tool_times = self.tool_calls.setdefault(tool, deque())
            _forget_older_than(tool_times, now, limits.repeat_window_seconds)
            tool_times.append(now)
            if len(tool_times) > limits.tool_hammer_limit:
                trips.append(make_trip(
                    LoopType.TOOL_HAMMERING, self.agent_id,
                    f"agent '{self.agent_id}' called '{tool}' {len(tool_times)} times with changing arguments",
                    enforce, refuses=False, tool_call=tool, call_count=len(tool_times),
                ))
        return trips

    def _check_same_call(self, tool: str, key: tuple, count: int, limits: Limits, enforce: bool) -> "list[Trip]":
        """Same tool, same arguments, past the limit. Refused unless its results are still changing."""
        limit = limits.structural_call_limit
        if count <= limit:
            return []
        streak = self.call_results.get(key)
        if limits.same_result_limit is not None and streak and streak[1] < limits.same_result_limit:
            # A poll whose answer keeps changing (job status, a growing log) is waiting, not looping.
            return [make_trip(
                LoopType.REPEATS_NEW_RESULTS, self.agent_id,
                f"agent '{self.agent_id}' called '{tool}' with the same arguments {count} times "
                f"(limit {limit}), but the results are still changing, so it is not refused",
                enforce, refuses=False, tool_call=tool, call_count=count,
            )]
        seen = f"the last {streak[1]} with the same result" if streak else "with no results recorded"
        return [make_trip(
            LoopType.STRUCTURAL, self.agent_id,
            f"agent '{self.agent_id}' called '{tool}' with the same arguments {count} times, {seen} (limit {limit})",
            enforce, tool_call=tool, tool_variants=sorted(self.variants[tool]), call_count=count,
            name_only=False, results="unchanged" if streak else "not recorded",
        )]

    def _check_name_only(self, tool: str, count: int, limits: Limits, enforce: bool) -> "list[Trip]":
        """No arguments given: warn when one tool is called often. Refuse only if a limit is set (strict)."""
        limit = limits.name_only_call_limit
        if limit is not None and count > limit:
            return [make_trip(
                LoopType.STRUCTURAL, self.agent_id,
                f"agent '{self.agent_id}' called '{tool}' {count} times with no arguments given (limit {limit})",
                enforce, tool_call=tool, tool_variants=sorted(self.variants[tool]), call_count=count,
                name_only=True,
            )]
        if limits.name_only_warn_limit is None or count <= limits.name_only_warn_limit:
            return []
        return [make_trip(
            LoopType.NAME_ONLY_REPEATS, self.agent_id,
            f"agent '{self.agent_id}' called '{tool}' {count} times with no arguments given. "
            f"Pass args_hash so a loop can be told from honest work",
            enforce, refuses=False, tool_call=tool, call_count=count,
        )]

    def _check_same_result(self, tool: str, limits: Limits, enforce: bool) -> "list[Trip]":
        """The tool keeps returning exactly the same thing: the agent is asking again without getting anywhere."""
        streak = self.result_streaks.get(tool)
        if limits.same_result_limit is None or not streak or streak[1] < limits.same_result_limit:
            return []
        return [make_trip(
            LoopType.SAME_RESULT, self.agent_id,
            f"agent '{self.agent_id}' got the same result from '{tool}' {streak[1]} times in a row",
            enforce, refuses=(limits.same_result_action == "refuse"), tool_call=tool, in_a_row=streak[1],
        )]

    def _check_caps(self, limits: Limits, enforce: bool) -> "list[Trip]":
        """Hard ceilings for one run: number of steps and money spent."""
        self.steps += 1
        trips = []
        if limits.max_steps is not None and self.steps > limits.max_steps:
            trips.append(make_trip(
                LoopType.STEP_CAP, self.agent_id,
                f"agent '{self.agent_id}' used all {limits.max_steps} allowed steps",
                enforce, steps=self.steps, max_steps=limits.max_steps,
            ))
        if limits.max_cost_usd is not None and self.spent_usd >= limits.max_cost_usd:
            trips.append(make_trip(
                LoopType.COST_CAP, self.agent_id,
                f"agent '{self.agent_id}' reached its ${limits.max_cost_usd:.2f} spending cap",
                enforce, spent_usd=round(self.spent_usd, 4), max_cost_usd=limits.max_cost_usd,
            ))
        return trips

    def _check_cycle(self, enforce: bool) -> "list[Trip]":
        """A short cycle of tools repeating three times over, like search, read, search, read, search, read."""
        tools = list(self.recent_tools)
        for period in (2, 3):
            needed = period * 3
            if len(tools) < needed:
                continue
            tail = tools[-needed:]
            pattern = tail[:period]
            if len(set(pattern)) > 1 and tail == pattern * 3:
                return [make_trip(
                    LoopType.CIRCULAR_CALLS, self.agent_id,
                    f"agent '{self.agent_id}' is cycling through {' -> '.join(pattern)} over and over",
                    enforce, refuses=False, pattern=pattern,
                )]
        return []

    def _check_score(self, now: datetime, limits: Limits, enforce: bool) -> "list[Trip]":
        """Compare this window to the agent's own normal. Shadow by default; can pause if the team opts in."""
        self.score.add_call(now, limits.velocity_window_seconds)
        spike = self.score.score(limits.score_multiplier, limits.velocity_window_seconds)
        if spike is None:
            return []
        pauses = limits.score_action == "pause"
        if pauses:
            self.paused_until = now + timedelta(seconds=limits.pause_seconds)
        return [make_trip(
            LoopType.SPIKE_SCORE, self.agent_id,
            f"agent '{self.agent_id}' is running at {spike['score']}x its usual rate or output size",
            enforce, refuses=pauses, **spike,
        )]
