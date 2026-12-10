"""
loop_guard/replay.py - run a recorded trace of agent calls through the guard and see what it would have caught.

    savi-loop-guard replay trace.jsonl

This is the "try it on MY data" path. It reads a JSON-lines file (one tool call per line),
replays the calls in time order on the calls' own timestamps (so a day of traffic replays in
a second), and prints the same report the demo prints. Shadow mode by default, so nothing is
"blocked": you just learn what would have been.

Privacy: call arguments are fingerprinted locally into a short hash and never printed, stored
or sent anywhere. The guard needs only to know whether two calls had the same arguments.

Each line is a JSON object. Only the first three fields are required:

    agent_id     who made the call                   (alias: agent)
    tool         the tool called                     (aliases: tool_call, tool_name)
    timestamp    ISO 8601 text, or epoch seconds     (aliases: time, ts)
    args         the call's arguments, any JSON value (hashed, never kept)
    args_hash    use this instead of args if you already hash them yourself
    result       what the call returned, any JSON value (hashed, never kept)
    result_hash  use this instead of result if you already hash it yourself
    cost_usd     what the call cost
    tokens_out   output tokens
    span_id, parent_span_id   to enable the call tree and the nesting signals
"""
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterable, Optional

from loop_guard.detector import CallEvent, LoopGuard, _is_empty_result
from loop_guard.protect import fingerprint_args
from loop_guard.report import Report

MAX_PROBLEMS_KEPT = 5       # how many "line N was skipped because ..." messages to remember
MAX_FIRST_FLAGS = 10        # how many first-time flags to list in the summary
MILLISECOND_EPOCH = 1e11    # an epoch number bigger than this is milliseconds, not seconds


@dataclass
class FirstFlag:
    """The first time one rule fired for one agent: enough to point a person at the right place."""
    when: datetime
    agent_id: str
    rule: str
    summary: str
    would_refuse: bool      # False for signals, which never refuse a call


@dataclass
class ReplayResult:
    guard: LoopGuard
    lines_read: int = 0
    calls_replayed: int = 0
    skipped: int = 0
    problems: "list[str]" = field(default_factory=list)       # the first few reasons lines were skipped
    first_flags: "list[FirstFlag]" = field(default_factory=list)
    first_call: Optional[datetime] = None
    last_call: Optional[datetime] = None

    @property
    def report(self) -> Report:
        return self.guard.report()

    @property
    def would_refuse_any(self) -> bool:
        return any(s.would_refuse for s in self.report.agents.values())


# Reading the file

def _parse_time(value) -> datetime:
    """ISO 8601 text or epoch seconds (or milliseconds) -> an aware UTC datetime."""
    if isinstance(value, bool) or value is None:
        raise ValueError("timestamp is missing")
    if isinstance(value, (int, float)):
        seconds = value / 1000 if value > MILLISECOND_EPOCH else value
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        raise ValueError(f"timestamp {value!r} is not ISO 8601 (like 2026-01-01T09:00:00Z) or epoch seconds") from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)   # no zone given: assume UTC


def _first_present(obj: dict, *names: str):
    for name in names:
        if obj.get(name) is not None:
            return obj[name]
    return None


def parse_line(text: str, line_number: int):
    """One line -> (CallEvent, cost_usd, tokens_out, result_hash). Raises ValueError with a plain reason if unusable."""
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"not valid JSON ({exc.msg})") from None
    if not isinstance(obj, dict):
        raise ValueError("expected a JSON object")

    agent_id = _first_present(obj, "agent_id", "agent")
    if not agent_id:
        raise ValueError("no agent_id")
    tool = _first_present(obj, "tool", "tool_call", "tool_name")
    when = _parse_time(_first_present(obj, "timestamp", "time", "ts"))

    if obj.get("args_hash") is not None:
        args_hash = str(obj["args_hash"])
    elif "args" in obj:
        args_hash = fingerprint_args(obj["args"])
    else:
        args_hash = None    # no arguments given: repeats are then counted by tool name, and only warned about

    if obj.get("result_hash") is not None:
        result_hash = str(obj["result_hash"])
    elif "result" in obj and not _is_empty_result(obj["result"]):
        result_hash = fingerprint_args(obj["result"])
    else:
        result_hash = None

    event = CallEvent(
        span_id=str(obj.get("span_id") or f"line-{line_number}"),
        agent_id=str(agent_id),
        timestamp=when,
        parent_span_id=obj.get("parent_span_id"),
        tool_call=str(tool) if tool else None,
        args_hash=args_hash,
    )
    return event, float(obj.get("cost_usd") or 0), int(obj.get("tokens_out") or 0), result_hash


# Running it

def run_replay(lines: Iterable[str], guard: Optional[LoopGuard] = None) -> ReplayResult:
    """Replay every usable line through `guard` (a default shadow-mode guard if none is given)."""
    result = ReplayResult(guard=guard or LoopGuard(mode="shadow"))

    parsed = []
    for number, text in enumerate(lines, start=1):
        if not text.strip():
            continue                                    # blank lines are not worth mentioning
        result.lines_read += 1
        try:
            parsed.append(parse_line(text, number))
        except ValueError as problem:
            result.skipped += 1
            if len(result.problems) < MAX_PROBLEMS_KEPT:
                result.problems.append(f"line {number}: {problem}")

    # Real logs are rarely perfectly ordered. sorted() is stable, so equal timestamps keep file order.
    parsed.sort(key=lambda item: item[0].timestamp)

    flagged = set()
    for event, cost_usd, tokens_out, result_hash in parsed:
        decision = result.guard.check_call(event)
        if cost_usd or tokens_out:
            result.guard.add_spend(event.agent_id, cost_usd, tokens_out)   # the call really happened, so it cost this
        if result_hash and event.tool_call:
            result.guard.record_result(event.agent_id, event.tool_call, result_hash=result_hash,
                                       args_hash=event.args_hash)

        for trip in decision.trips:
            key = (trip.agent_id, trip.kind)
            if key not in flagged and len(result.first_flags) < MAX_FIRST_FLAGS:
                flagged.add(key)
                result.first_flags.append(FirstFlag(event.timestamp, trip.agent_id, trip.kind.value,
                                                    trip.summary, trip.refuses_call))

    result.calls_replayed = len(parsed)
    if parsed:
        result.first_call, result.last_call = parsed[0][0].timestamp, parsed[-1][0].timestamp
    return result


# Showing it

def _clock(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def render_text(result: ReplayResult, source: str) -> str:
    """The human-readable summary printed by `savi-loop-guard replay`."""
    agents = len(result.report.agents)
    lines = [f"Replay of {source}: {result.calls_replayed:,} calls from {agents} agent{'s' if agents != 1 else ''}"]
    if result.first_call:
        lines[0] += f", {_clock(result.first_call)} to {_clock(result.last_call)} UTC"
    if result.skipped:
        lines.append(f"Skipped {result.skipped} unusable line{'s' if result.skipped != 1 else ''}:")
        lines += [f"  {problem}" for problem in result.problems]
        if result.skipped > len(result.problems):
            lines.append(f"  ... and {result.skipped - len(result.problems)} more")
    lines += ["", result.report.text()]

    if result.first_flags:
        lines += ["", "First time each flag fired:"]
        for flag in result.first_flags:
            kind = "would refuse" if flag.would_refuse else "signal only"
            lines.append(f"  {_clock(flag.when)}  [{kind}]  {flag.summary}")
    else:
        lines += ["", "Nothing was flagged."]
    lines += ["", "Arguments were fingerprinted locally and are not shown or stored."]
    return "\n".join(lines)


def render_json(result: ReplayResult, source: str) -> str:
    """The same facts as machine-readable JSON, for scripts and CI."""
    return json.dumps({
        "source": source,
        "calls_replayed": result.calls_replayed,
        "lines_skipped": result.skipped,
        "problems": result.problems,
        "first_call": result.first_call.isoformat() if result.first_call else None,
        "last_call": result.last_call.isoformat() if result.last_call else None,
        "would_refuse_any": result.would_refuse_any,
        "report": result.report.as_dict(),
        "first_flags": [{"time": f.when.isoformat(), "agent_id": f.agent_id, "rule": f.rule,
                         "summary": f.summary, "would_refuse": f.would_refuse} for f in result.first_flags],
    }, indent=2)
