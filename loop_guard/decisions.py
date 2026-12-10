"""
loop_guard/decisions.py - the words the guard uses to say what it decided about a call.

A call produces a Decision. A Decision holds zero or more Trips (flags). Each Trip says
which rule fired, whether it is the kind that refuses calls, and whether it is actually
refusing right now (it is not in shadow mode).
"""
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class LoopType(str, Enum):
    """Every reason the guard can raise a flag. The values are stable strings, safe to log or alert on."""

    # Rules that can refuse a call
    VELOCITY = "velocity_loop"        # too many calls inside the time window
    STRUCTURAL = "structural_loop"    # the same tool with the same arguments, again and again
    PAUSED = "agent_paused"           # the agent is cooling down after a velocity trip
    STEP_CAP = "step_cap"             # the run used up its max_steps
    COST_CAP = "cost_cap"             # the run used up its max_cost_usd

    # Signals: recorded and reported, they never refuse a call on their own
    SPIKE_SCORE = "spike_score"            # call rate or output size far above this agent's own normal
    TOOL_HAMMERING = "tool_hammering"      # one tool called very often, with changing arguments
    CIRCULAR_CALLS = "circular_calls"      # a short cycle of tools repeating (a, b, a, b, a, b)
    RECURSIVE_CALLS = "recursive_calls"    # an agent calling itself, nested deeper and deeper
    AGENTS_PING_PONG = "agents_calling_each_other"  # agent A -> agent B -> agent A
    NAME_ONLY_REPEATS = "name_only_repeats"  # one tool called often with no arguments to tell the calls apart
    SAME_RESULT = "same_result"              # one tool returned the same result again and again (can refuse)
    REPEATS_NEW_RESULTS = "repeats_with_new_results"  # same call past the repeat limit, but its results change


# Kinds that refuse the call when the guard is enforcing.
REFUSING_KINDS = {LoopType.VELOCITY, LoopType.STRUCTURAL, LoopType.PAUSED, LoopType.STEP_CAP, LoopType.COST_CAP}

# Kinds worth alerting a human about. PAUSED is left out because the VELOCITY alert already told them.
ALERT_KINDS = {LoopType.VELOCITY, LoopType.STRUCTURAL, LoopType.STEP_CAP, LoopType.COST_CAP,
               LoopType.SPIKE_SCORE}   # not SAME_RESULT: tools with a fixed reply like {"ok": true} would page people


@dataclass
class Trip:
    kind: LoopType
    agent_id: str
    summary: str          # one plain-English sentence, safe to show to a person
    details: dict         # the numbers behind it (always has "type" and "agent_id")
    refuses_call: bool    # this kind of flag refuses calls when enforcing
    enforced: bool        # ...and the guard IS enforcing, so this call is refused


def make_trip(kind: LoopType, agent_id: str, summary: str, enforce: bool,
              refuses: Optional[bool] = None, **details) -> Trip:
    """Build a Trip. `refuses` overrides the default for kinds that can be switched (spike score, same result)."""
    if refuses is None:
        refuses = kind in REFUSING_KINDS
    return Trip(
        kind=kind,
        agent_id=agent_id,
        summary=summary,
        details={"type": kind, "agent_id": agent_id, **details},
        refuses_call=refuses,
        enforced=refuses and enforce,
    )


@dataclass
class Decision:
    """What the guard says about one call."""
    trips: "list[Trip]" = field(default_factory=list)

    @property
    def allowed(self) -> bool:
        """False means the call should not run (only possible while enforcing)."""
        return not any(t.enforced for t in self.trips)

    @property
    def would_refuse(self) -> bool:
        """True if a refusing rule fired, even in shadow mode where the call is still allowed."""
        return any(t.refuses_call for t in self.trips)

    @property
    def blocking_trip(self) -> "Optional[Trip]":
        """The first trip that is actually refusing this call, or None."""
        return next((t for t in self.trips if t.enforced), None)


class LoopDetected(Exception):
    """Raised instead of running a call that the guard refuses."""

    def __init__(self, loop_type: str, details: dict, summary: Optional[str] = None):
        self.loop_type = loop_type
        self.details = details
        self.summary = summary      # one plain-English sentence, e.g. "agent 'bot' called 'search' ... 6 times"
        # Print the plain sentence when we have it; otherwise the numbers, without the internal "type" key.
        shown = summary or {k: v for k, v in details.items() if k != "type"}
        super().__init__(f"Loop detected ({loop_type}): {shown}")


class LoopGuardError(RuntimeError):
    """The guard itself failed and fail_open=False, so the call is refused to be safe."""
