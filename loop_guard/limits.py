"""
loop_guard/limits.py - every tunable number in one place, validated when set.

The three headline limits use the same defaults and allowed ranges as SAVI's hosted
loop detection (https://www.datagras.com/savi/platform/loop-detection), so what you
tune here carries over.
"""
from dataclasses import dataclass
from typing import Optional

# (lowest, highest) allowed value for each headline limit.
BOUNDS = {
    "velocity_call_limit": (2, 10_000),
    "velocity_window_seconds": (5, 300),
    "pause_seconds": (30, 3_600),
}


@dataclass
class Limits:
    # Call-rate rule: more than `velocity_call_limit` calls in `velocity_window_seconds` pauses the agent.
    velocity_call_limit: int = 20
    velocity_window_seconds: float = 30
    pause_seconds: float = 120

    # Repeat rule: the same tool with the same arguments more than this many times, while its
    # results are not changing (or are not known).
    structural_call_limit: int = 5
    repeat_window_seconds: float = 3_600
    tool_fuzzy_similarity_threshold: float = 0.70

    # Repeats when no arguments are given (args_hash is None). On public agent traces every count-based
    # refusal here blocked honest runs, so by default it only warns. preset="strict" refuses above 5.
    name_only_warn_limit: Optional[int] = 10
    name_only_call_limit: Optional[int] = None       # None = never refuse on this count

    # The same result again and again (needs @protect or record_result). Also how many identical
    # results in a row count as "not changing" for the repeat rule.
    same_result_limit: Optional[int] = 5             # None = off, and results are not hashed at all
    same_result_action: str = "signal"               # "signal" = only report, "refuse" = refuse the next call

    # Per-run caps (off by default).
    max_steps: Optional[int] = None
    max_cost_usd: Optional[float] = None

    # Shadow signals.
    tool_hammer_limit: int = 50    # same tool, changing arguments: busy agents do this legitimately, so be generous
    max_recursion_depth: int = 5
    score_multiplier: float = 4.0
    score_action: str = "shadow"   # "shadow" = only alert, "pause" = also pause the agent

    def __post_init__(self) -> None:
        for name, (low, high) in BOUNDS.items():
            value = getattr(self, name)
            if not low <= value <= high:
                raise ValueError(f"{name} must be between {low} and {high} (got {value})")
        if self.structural_call_limit < 1:
            raise ValueError(f"structural_call_limit must be at least 1 (got {self.structural_call_limit})")
        if self.repeat_window_seconds <= 0:
            raise ValueError(f"repeat_window_seconds must be above 0 (got {self.repeat_window_seconds})")
        if not 0 < self.tool_fuzzy_similarity_threshold <= 1:
            raise ValueError("tool_fuzzy_similarity_threshold must be above 0 and at most 1 "
                             f"(got {self.tool_fuzzy_similarity_threshold})")
        if self.name_only_call_limit is not None and self.name_only_call_limit < 1:
            raise ValueError(f"name_only_call_limit must be at least 1 or None (got {self.name_only_call_limit})")
        if self.name_only_warn_limit is not None and (
                self.name_only_warn_limit < 1
                or (self.name_only_call_limit is not None and self.name_only_warn_limit >= self.name_only_call_limit)):
            raise ValueError("name_only_warn_limit must be at least 1 and below name_only_call_limit, or None "
                             f"(got {self.name_only_warn_limit} with a call limit of {self.name_only_call_limit})")
        if self.same_result_limit is not None and self.same_result_limit < 2:
            raise ValueError(f"same_result_limit must be at least 2 or None (got {self.same_result_limit})")
        if self.same_result_action not in ("signal", "refuse"):
            raise ValueError(f"same_result_action must be 'signal' or 'refuse' (got {self.same_result_action!r})")
        if self.max_steps is not None and self.max_steps < 1:
            raise ValueError(f"max_steps must be at least 1 or None (got {self.max_steps})")
        if self.max_cost_usd is not None and self.max_cost_usd <= 0:
            raise ValueError(f"max_cost_usd must be above 0 or None (got {self.max_cost_usd})")
        if self.tool_hammer_limit < 1 or self.max_recursion_depth < 1:
            raise ValueError("tool_hammer_limit and max_recursion_depth must be at least 1")
        if self.score_multiplier <= 1:
            raise ValueError(f"score_multiplier must be above 1 (got {self.score_multiplier})")
        if self.score_action not in ("shadow", "pause"):
            raise ValueError(f"score_action must be 'shadow' or 'pause' (got {self.score_action!r})")


# Named starting points. "balanced" is the default; "strict" refuses repeats without arguments the
# way 0.1.0 did (after 5), for teams that prefer false alarms to missed loops.
PRESETS = {
    "balanced": {},
    "strict": {"name_only_call_limit": 5, "name_only_warn_limit": None},
}
