"""
loop_guard/detector.py - the public LoopGuard class.

Three ways to use it, from lightest to strongest:

  record() + check()   Passive audit. Look back over remembered calls and list problems.
                       Never blocks anything. (This is the original v0.1 API.)
  check_call(event)    Live decision for one call. Obeys `mode`: "shadow" (default) only
                       reports, "enforce" tells you to refuse the call.
  check_before_call()  Same live decision, but ALWAYS raises LoopDetected if a rule trips.
                       (Original v0.1 name, kept so existing code keeps working.)

Live decisions judge only the call being made right now, remember only the recent past,
and an agent that trips the call-rate rule is paused for `pause_seconds` and then
released automatically. The heavy lifting lives in agent_state.py; this file wires it
to alerts, the audit log, statistics and the passive API.
"""
import logging
import threading
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field, fields, replace
from datetime import datetime, timezone
from typing import Callable, Optional

from loop_guard.agent_state import AgentState
from loop_guard.alerts import Alerter
from loop_guard.audit import AuditLog
from loop_guard.decisions import (ALERT_KINDS, Decision, LoopDetected, LoopGuardError,  # noqa: F401 (re-exported)
                                  LoopType, Trip, raise_for)
from loop_guard.limits import PRESETS, Limits
from loop_guard.report import AgentStats, Report, render_call_tree
from loop_guard.rules import Rule
from loop_guard.signals import ancestry_signals
from loop_guard.tool_names import _canonical_tool, _jaccard, _tool_tokens  # noqa: F401 (older imports use these)

logger = logging.getLogger("loop_guard")

MODES = ("shadow", "enforce")
_FROM_PRESET = object()   # "not given": take the value from the preset


@dataclass(slots=True)
class CallEvent:
    """One agent/tool call. Nothing here requires a SAVI account or reads from SAVI in any way.

    Only agent_id, timestamp, tool_call and args_hash drive the checks; the rest is
    bookkeeping (call tree, cost).

    `args_hash` is a short fingerprint of the call's arguments (see fingerprint_args).
    Leave it None if you do not have one: repeats are then counted by tool name alone.

    `timestamp` should be timezone-aware, e.g. datetime.now(timezone.utc). Mixing naive and
    aware timestamps for one agent raises TypeError rather than guessing.
    """
    span_id: str
    agent_id: Optional[str]
    timestamp: datetime
    parent_span_id: Optional[str] = None
    model: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    tool_call: Optional[str] = None
    children: list = field(default_factory=list)
    args_hash: Optional[str] = None


class LoopGuard:
    def __init__(
        self,
        velocity_window_seconds: float = 30,
        velocity_call_limit: int = 20,
        structural_call_limit: int = 5,
        tool_fuzzy_similarity_threshold: float = 0.70,
        *,
        pause_seconds: float = 120,
        repeat_window_seconds: float = 3_600,
        max_steps: Optional[int] = None,
        max_cost_usd: Optional[float] = None,
        preset: str = "balanced",
        name_only_call_limit=_FROM_PRESET,
        name_only_warn_limit=_FROM_PRESET,
        same_result_limit: Optional[int] = 5,
        same_result_action: str = "signal",
        tool_hammer_limit: int = 50,
        max_recursion_depth: int = 5,
        score_multiplier: float = 4.0,
        score_action: str = "shadow",
        mode: str = "shadow",
        fail_open: bool = True,
        notifiers: "Optional[list[Callable]]" = None,
        alert_cooldown_seconds: float = 300,
        audit_path: Optional[str] = None,
        audit_secret: Optional[str] = None,
        max_history: int = 10_000,
        clock: "Optional[Callable[[], datetime]]" = None,
        rules: "Optional[list[Rule]]" = None,
        approver: "Optional[Callable[[dict], bool]]" = None,
    ):
        """
        The first four arguments are the original v0.1 ones. Everything after the `*` is new
        and keyword-only. Every limit is validated up front (see limits.py for the ranges).

        preset          "balanced" (default) or "strict". With no arguments given, balanced only warns
                        (above 10 calls an hour); strict refuses above 5, as 0.1.0 did. Passing
                        name_only_call_limit or name_only_warn_limit overrides the preset.
        mode            "shadow" (default): record and report, never refuse. "enforce": refuse.
                        Only check_call() and @protect obey this; check_before_call() always refuses.
        fail_open       If the guard itself breaks, let the call through (True) or refuse it (False).
        notifiers       Functions called with an alert dict. See loop_guard.alerts.
        alert_cooldown_seconds
                        The same agent + rule is logged, audited and alerted at most once per this
                        many seconds. report() still counts every occurrence.
        audit_path      JSON-lines file for flags and settings changes. audit_secret signs each line.
        max_history     How many calls the passive check() can look back over.
        clock           Where "now" comes from for @protect. Tests pass a fake one.
        rules           Tool rules checked on each call's arguments (see loop_guard.rules). They follow
                        `mode` unless a rule has its own.
        approver        Called with a request dict when an enforcing approval rule trips; the call runs
                        only if it returns True. With no approver, such calls are refused.
        """
        if preset not in PRESETS:
            raise ValueError(f"preset must be one of {sorted(PRESETS)} (got {preset!r})")
        chosen = {"name_only_call_limit": name_only_call_limit, "name_only_warn_limit": name_only_warn_limit}
        name_only = {k: v for k, v in chosen.items() if v is not _FROM_PRESET}
        if "name_only_call_limit" in name_only and "name_only_warn_limit" not in name_only:
            name_only["name_only_warn_limit"] = name_only["name_only_call_limit"] // 2 or None   # warn at half
        self.preset = preset
        self.limits = Limits(
            **{**PRESETS[preset], **name_only},
            same_result_limit=same_result_limit,
            same_result_action=same_result_action,
            velocity_call_limit=velocity_call_limit,
            velocity_window_seconds=velocity_window_seconds,
            pause_seconds=pause_seconds,
            structural_call_limit=structural_call_limit,
            repeat_window_seconds=repeat_window_seconds,
            tool_fuzzy_similarity_threshold=tool_fuzzy_similarity_threshold,
            max_steps=max_steps,
            max_cost_usd=max_cost_usd,
            tool_hammer_limit=tool_hammer_limit,
            max_recursion_depth=max_recursion_depth,
            score_multiplier=score_multiplier,
            score_action=score_action,
        )
        self.mode = self._valid_mode(mode)
        self.fail_open = fail_open
        self.max_history = max_history
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.alerter = Alerter(notifiers, alert_cooldown_seconds)
        self.audit = AuditLog(audit_path, audit_secret)
        self.rules: "list[Rule]" = self._valid_rules(rules)
        self.approver = approver
        self._warned_no_arguments: "set[str]" = set()
        if any(r.kind == "approval_above" for r in self.rules) and approver is None:
            logger.warning("loop-guard has an approval rule but no approver, so calls that need approval "
                           "will be refused when enforcing. Pass approver=... to ask someone.")

        self._lock = threading.RLock()                # one lock: the guard is safe to share between threads
        self._events: "OrderedDict[str, CallEvent]" = OrderedDict()   # remembered calls, newest last
        self._orphans: "dict[str, list[CallEvent]]" = defaultdict(list)
        self._spans: OrderedDict = OrderedDict()       # span_id -> (agent_id, parent_span_id)
        self._flagged: OrderedDict = OrderedDict()     # span_id -> flag names, for call_tree()
        self._states: "dict[str, AgentState]" = {}
        self._stats: "dict[str, AgentStats]" = {}
        self._last_would_refuse: "dict[str, bool]" = {}
        self._last_noted: dict = {}                    # (agent, rule) -> when we last logged / audited / alerted it
        self._warned_name_only = False

        if self.mode == "shadow":
            # WARNING, not INFO: Python hides INFO by default, and nobody should mistake shadow mode for protection.
            logger.warning("loop-guard is in SHADOW mode: it reports what it would block but blocks nothing. "
                           "Pass mode='enforce' to block.")

    # Passive audit (the original v0.1 API)

    def record(self, event: CallEvent) -> None:
        """Remember `event` and link it into the call tree by parent_span_id (out-of-order arrival is
        handled). Never raises, never blocks. Only the newest `max_history` calls are kept."""
        with self._lock:
            self._events[event.span_id] = event
            self._events.move_to_end(event.span_id)
            while len(self._events) > self.max_history:
                self._events.popitem(last=False)

            if event.parent_span_id and event.parent_span_id in self._events:
                self._events[event.parent_span_id].children.append(event)
            elif event.parent_span_id:
                if len(self._orphans) >= self.max_history:
                    self._orphans.clear()   # parents that never arrive must not pile up forever
                self._orphans[event.parent_span_id].append(event)
            for orphan in self._orphans.pop(event.span_id, []):
                event.children.append(orphan)

    def check(self) -> "list[dict]":
        """Look back over every remembered call and list the problems found. Passive: nothing is blocked.

        This is an audit of history, so it keeps reporting a burst even hours later. For a live
        decision about the call you are about to make, use check_call() or check_before_call().
        """
        with self._lock:   # record() may run on another thread; copy the history before reading it
            limits = self.limits
            remembered = list(self._events.values())
        issues: "list[dict]" = []
        by_agent: "dict[str, list[CallEvent]]" = defaultdict(list)
        for e in remembered:
            if e.agent_id:
                by_agent[e.agent_id].append(e)

        for agent_id, events in by_agent.items():
            events.sort(key=lambda e: e.timestamp)

            # Velocity: any run of (limit + 1) calls that fits inside the window.
            for i in range(len(events) - limits.velocity_call_limit):
                window = events[i: i + limits.velocity_call_limit + 1]
                elapsed = (window[-1].timestamp - window[0].timestamp).total_seconds()
                if elapsed <= limits.velocity_window_seconds:
                    issues.append({"type": LoopType.VELOCITY, "agent_id": agent_id,
                                   "elapsed_s": elapsed, "call_count": len(window)})
                    break

            # Structural: the same tool (fuzzy-matched by name) more than the limit, over everything remembered.
            seen: "dict[str, set]" = {}
            counts: "dict[str, int]" = defaultdict(int)
            spellings: "dict[str, set]" = defaultdict(set)
            for e in events:
                if not e.tool_call:
                    continue
                canonical = _canonical_tool(e.tool_call, seen, limits.tool_fuzzy_similarity_threshold)
                counts[canonical] += 1
                spellings[canonical].add(e.tool_call)
            for canonical, count in counts.items():
                if count > limits.structural_call_limit:
                    issues.append({"type": LoopType.STRUCTURAL, "agent_id": agent_id, "tool_call": canonical,
                                   "tool_variants": sorted(spellings[canonical]), "call_count": count})
        return issues

    # Live decisions

    def check_call(self, event: CallEvent, arguments: Optional[dict] = None) -> Decision:
        """Decide about one call, obeying `mode`. Safe by default: if the guard itself fails, the
        error is logged and the call is allowed (fail_open=True). Returns a Decision; raises nothing
        for a refused call, the caller (or @protect) acts on decision.allowed.

        `arguments` (name -> value) is what tool rules are checked against. It is read, never stored."""
        try:
            return self._decide(event, enforce=(self.mode == "enforce"), arguments=arguments)
        except Exception as exc:
            logger.exception("loop-guard failed while checking a call")
            if self.fail_open:
                return Decision()
            raise LoopGuardError("loop-guard could not check this call and fail_open is False") from exc

    def check_before_call(self, event: CallEvent, arguments: Optional[dict] = None) -> None:
        """Same live decision, but always enforcing: raises LoopDetected (RuleBroken for a tool rule) if a
        refusing rule trips on this call (or the agent is paused). Ignores `mode`. Errors inside the guard
        are not swallowed."""
        raise_for(self._decide(event, enforce=True, arguments=arguments))

    def protect(self, agent_id: str, *, tool: Optional[str] = None, cost_of: Optional[Callable] = None):
        """Decorator: guard a function (sync or async). See loop_guard/protect.py."""
        from loop_guard.protect import protect
        return protect(self, agent_id, tool=tool, cost_of=cost_of)

    def _decide(self, event: CallEvent, enforce: bool, arguments: Optional[dict] = None) -> Decision:
        with self._lock:
            decision = self._judge(event, enforce, arguments)
        if decision.trips:
            self._ask_approver(event, decision, arguments)   # outside the lock: a person may take minutes
        with self._lock:
            if event.agent_id:
                self._after_decision(event, decision)
        return decision

    def _judge(self, event: CallEvent, enforce: bool, arguments: Optional[dict]) -> Decision:
        """Every trip for this call, loop rules and tool rules together. Caller holds the lock."""
        self.record(event)
        if not event.agent_id:
            return Decision()   # calls with no agent id cannot be tracked

        if event.tool_call and event.args_hash is None and not self._warned_name_only:
            self._warned_name_only = True
            if self.limits.name_only_call_limit is None:
                effect = "the guard can warn about repeats but will not refuse them"
            else:
                effect = f"a tool is refused above {self.limits.name_only_call_limit} calls an hour"
            logger.warning("loop-guard: calls to '%s' have no args_hash, so repeats are counted by tool name "
                           "only and %s. Pass args_hash, or use @guard.protect, for precise detection.",
                           event.tool_call, effect)

        state = self._states.setdefault(event.agent_id, AgentState(event.agent_id))
        trips = state.judge(event, self.limits, enforce)
        trips += ancestry_signals(event, self._spans, self.limits, enforce)
        trips += self._rule_trips(event, enforce, arguments)
        self._remember_span(event)
        return Decision(trips)

    def _rule_trips(self, event: CallEvent, enforce: bool, arguments: Optional[dict]) -> "list[Trip]":
        rules = [r for r in self.rules if r.tool == event.tool_call]
        if not rules:
            return []
        if arguments is None:
            if event.tool_call not in self._warned_no_arguments:
                self._warned_no_arguments.add(event.tool_call)
                logger.warning("loop-guard has rules for '%s' but was given no arguments for it, so they were "
                               "not checked. Use @guard.protect, or pass arguments= to check_call().",
                               event.tool_call)
            return []
        return [t for t in (r.check(event.agent_id, arguments, enforce) for r in rules) if t]

    def _ask_approver(self, event: CallEvent, decision: Decision, arguments: Optional[dict]) -> None:
        """Lift an enforced approval trip when the approver says yes. Asked only if nothing else refuses the call."""
        waiting = [t for t in decision.trips if t.enforced and t.kind == LoopType.NEEDS_APPROVAL]
        if not waiting or any(t.enforced and t.kind != LoopType.NEEDS_APPROVAL for t in decision.trips):
            return
        for trip in waiting:
            approved = False
            if self.approver is not None:
                request = {"agent_id": trip.agent_id, "tool": trip.details["tool"], "rule": trip.details["rule"],
                           "summary": trip.summary, "arguments": dict(arguments or {})}
                try:
                    approved = self.approver(request) is True
                except Exception:
                    logger.warning("loop-guard approver failed, so the call is refused", exc_info=True)
            trip.enforced = trip.refuses_call = not approved
            trip.details["approved"] = approved
            self.audit.write("approval", agent_id=trip.agent_id, rule=trip.details["rule"], approved=approved,
                             asked=self.approver is not None)

    def _remember_span(self, event: CallEvent) -> None:
        self._spans[event.span_id] = (event.agent_id, event.parent_span_id)
        while len(self._spans) > self.max_history:
            self._spans.popitem(last=False)

    def _after_decision(self, event: CallEvent, decision: Decision) -> None:
        """Bookkeeping once a decision is made: statistics, logs, audit trail, alerts."""
        self._stats.setdefault(event.agent_id, AgentStats()).record(decision)
        self._last_would_refuse[event.agent_id] = decision.would_refuse

        if decision.trips:
            self._flagged[event.span_id] = [t.kind.value for t in decision.trips]
            while len(self._flagged) > self.max_history:
                self._flagged.popitem(last=False)

        for trip in decision.trips:
            # A loop trips on call after call. Say it once per cooldown, not once per call, so a
            # runaway agent cannot flood the logs or the audit file. The report still counts every one.
            if not self._worth_noting(trip, event.timestamp):
                continue
            label = ("BLOCKED" if trip.enforced else "APPROVED" if trip.details.get("approved")
                     else "SHADOW, not blocking" if trip.refuses_call else "signal")
            logger.warning("loop-guard [%s] %s", label, trip.summary)
            self.audit.write("trip", agent_id=trip.agent_id, rule=trip.kind.value, enforced=trip.enforced,
                             summary=trip.summary, details=trip.details)
            if trip.kind in ALERT_KINDS:
                self.alerter.send(trip, event.timestamp)

    def _worth_noting(self, trip: Trip, now: datetime) -> bool:
        """True the first time an (agent, rule) pair fires, then False until `alert_cooldown_seconds` pass.
        Uses the event's own time (not the wall clock) so replays behave the same as live runs."""
        key = (trip.agent_id, trip.kind, trip.details.get("rule"))   # each tool rule is noted on its own
        last = self._last_noted.get(key)
        if last is not None and 0 <= (now - last).total_seconds() < self.alerter.cooldown_seconds:
            return False
        if len(self._last_noted) >= self.max_history:
            self._last_noted.clear()   # keep memory bounded if agent ids are endless
        self._last_noted[key] = now
        return True

    # Spend, runs and settings

    def add_spend(self, agent_id: str, cost_usd: float = 0.0, tokens_out: int = 0) -> None:
        """Tell the guard what a finished call cost. Feeds the cost cap, the spike score and the report."""
        with self._lock:
            state = self._states.setdefault(agent_id, AgentState(agent_id))
            state.add_spend(cost_usd, tokens_out)
            stats = self._stats.setdefault(agent_id, AgentStats())
            stats.spent_usd += cost_usd
            if self._last_would_refuse.get(agent_id):
                stats.avoidable_usd += cost_usd

    def record_result(self, agent_id: str, tool: str, result=None, *, result_hash: Optional[str] = None,
                      args_hash: Optional[str] = None) -> None:
        """Tell the guard what a call returned, so it can flag a tool that keeps giving the same answer.
        Pass the call's args_hash too: a repeated call whose results keep changing is then not refused.
        @protect does this for you. Empty results (None, True/False, "", [], {}) are ignored, because
        many honest tools always return them. Never raises: a result it cannot read is skipped."""
        if self.limits.same_result_limit is None:
            return
        try:
            if result_hash is None:
                if _is_empty_result(result):
                    return
                from loop_guard.protect import fingerprint_args
                result_hash = fingerprint_args(result)
            with self._lock:
                state = self._states.setdefault(agent_id, AgentState(agent_id))
                state.record_result(tool, result_hash, self.limits, args_hash)
        except Exception:
            logger.warning("loop-guard could not read the result of '%s'", tool, exc_info=True)

    def reset(self, agent_id: Optional[str] = None) -> None:
        """Start a fresh run: forget the recent past (and any pause) for one agent, or for all.
        Totals in report() are kept."""
        with self._lock:
            if agent_id is None:
                self._states.clear()
            else:
                self._states.pop(agent_id, None)
            self.audit.write("reset", agent_id=agent_id)

    def resume(self, agent_id: str) -> None:
        """Lift a pause early. (Pauses also end by themselves after pause_seconds.)"""
        with self._lock:
            state = self._states.get(agent_id)
            if state is not None:
                state.paused_until = None
                state.recent_calls.clear()
            self.audit.write("resume", agent_id=agent_id)

    def update_limits(self, *, actor: str, **changes) -> Limits:
        """Change limits while running. `actor` (who is doing it) is required so the audit trail always says who."""
        unknown = set(changes) - {f.name for f in fields(Limits)}
        if unknown:
            raise ValueError(f"unknown limit(s): {sorted(unknown)}. Valid: {[f.name for f in fields(Limits)]}")
        with self._lock:
            old = self.limits
            new = replace(old, **changes)   # re-validates everything
            diff = {k: [getattr(old, k), getattr(new, k)] for k in changes if getattr(old, k) != getattr(new, k)}
            self.limits = new
            self.audit.write("limits_changed", actor=actor, changes=diff)
        return new

    def update_rules(self, rules: "list[Rule]", *, actor: str) -> None:
        """Replace the tool rules while running. Audited with who did it and the rules before and after."""
        new = self._valid_rules(rules)
        with self._lock:
            old, self.rules = self.rules, new
            self.audit.write("rules_changed", actor=actor,
                             changes={"rules": [[r.as_dict() for r in old], [r.as_dict() for r in new]]})

    @staticmethod
    def _valid_rules(rules) -> "list[Rule]":
        rules = list(rules or [])
        for r in rules:
            if not isinstance(r, Rule):
                raise TypeError(f"rules must be Rule objects (got {type(r).__name__}); use loop_guard.load_rules "
                                "for JSON")
        return rules

    def set_mode(self, mode: str, *, actor: str) -> None:
        """Switch between "shadow" and "enforce". Audited, because this is the change that matters most."""
        with self._lock:
            old, self.mode = self.mode, self._valid_mode(mode)
            self.audit.write("mode_changed", actor=actor, changes={"mode": [old, self.mode]})

    @staticmethod
    def _valid_mode(mode: str) -> str:
        if mode not in MODES:
            raise ValueError(f"mode must be 'shadow' or 'enforce' (got {mode!r})")
        return mode

    # Views

    def report(self) -> Report:
        """Per-agent totals, including what shadow mode would have refused and what that would have saved."""
        with self._lock:
            return Report(self.mode, dict(self._stats))

    def call_tree(self, span_id: Optional[str] = None) -> str:
        """Indented text of who called whom (needs parent_span_id on events), with flagged calls marked."""
        with self._lock:
            return render_call_tree(self._events, self._flagged, span_id)


def _is_empty_result(result) -> bool:
    if result is None or isinstance(result, bool):
        return True
    try:
        return len(result) == 0
    except TypeError:
        return False   # numbers and other objects without a length are real results
