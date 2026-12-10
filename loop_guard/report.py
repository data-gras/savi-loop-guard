"""
loop_guard/report.py - turn what the guard saw into something a person can read and act on.

Two views:
  Report      - per-agent totals: calls, what was (or would have been) refused, and the money involved
  call_tree   - who called whom, as indented text, with flagged calls marked
"""
from collections import Counter
from dataclasses import dataclass, field
from typing import Optional

MAX_TREE_LINES = 60


@dataclass
class AgentStats:
    calls: int = 0
    refused: int = 0            # calls the guard actually refused (enforce mode)
    would_refuse: int = 0       # calls it would have refused (counted in both modes)
    spent_usd: float = 0.0
    avoidable_usd: float = 0.0  # cost reported for calls the guard would have refused
    reasons: Counter = field(default_factory=Counter)   # flag name -> how many times it fired

    def record(self, decision) -> None:
        self.calls += 1
        if not decision.allowed:
            self.refused += 1
        if decision.would_refuse:
            self.would_refuse += 1
        for trip in decision.trips:
            self.reasons[trip.kind.value] += 1


@dataclass
class Report:
    mode: str
    agents: "dict[str, AgentStats]"

    def as_dict(self) -> dict:
        return {
            "mode": self.mode,
            "agents": {name: {"calls": s.calls, "refused": s.refused, "would_refuse": s.would_refuse,
                              "spent_usd": round(s.spent_usd, 4), "avoidable_usd": round(s.avoidable_usd, 4),
                              "reasons": dict(s.reasons)}
                       for name, s in self.agents.items()},
        }

    def text(self) -> str:
        headline = ("SHADOW mode: nothing was blocked" if self.mode == "shadow" else "ENFORCE mode: refusals were real")
        lines = [f"Loop Guard report ({headline})", ""]
        if not self.agents:
            return "\n".join(lines + ["No calls were checked."])

        width = max(len(name) for name in self.agents) + 2
        lines.append(f"{'agent':<{width}}{'calls':>7}{'refused':>9}{'would refuse':>14}{'spent':>10}{'avoidable':>11}")
        for name, s in self.agents.items():
            lines.append(f"{name:<{width}}{s.calls:>7}{s.refused:>9}{s.would_refuse:>14}"
                         f"{'$' + format(s.spent_usd, '.3f'):>10}{'$' + format(s.avoidable_usd, '.3f'):>11}")

        reasons = Counter()
        for s in self.agents.values():
            reasons.update(s.reasons)
        if reasons:
            lines += ["", "Flags raised: " + ", ".join(f"{k} x{v}" for k, v in reasons.most_common())]
        lines += ["", "avoidable = the reported cost of calls the guard would have refused."]
        return "\n".join(lines)


def render_call_tree(events: dict, flagged: dict, root: Optional[str] = None) -> str:
    """Indented text of who called whom. `events` maps span_id -> CallEvent, `flagged` maps span_id -> flag names."""
    if root is not None:
        roots = [events[root]] if root in events else []
    else:   # a root is any call whose parent we do not know about
        roots = [e for e in events.values() if not e.parent_span_id or e.parent_span_id not in events]

    lines: "list[str]" = []

    def walk(event, depth: int) -> None:
        if len(lines) >= MAX_TREE_LINES:
            return
        marks = flagged.get(event.span_id)
        flag = f"   [!] {', '.join(marks)}" if marks else ""
        lines.append(f"{'  ' * depth}- {event.agent_id or '?'}  {event.tool_call or '(no tool)'}{flag}")
        for child in event.children:
            walk(child, depth + 1)

    for event in roots:
        walk(event, 0)
    if len(lines) >= MAX_TREE_LINES:
        lines.append(f"... (showing the first {MAX_TREE_LINES} lines)")
    return "\n".join(lines) if lines else "(no calls recorded)"
