"""Shared test helpers: build events on a fixed fake clock so no test depends on wall-clock time."""
import itertools
from datetime import datetime, timedelta, timezone

from loop_guard import CallEvent, fingerprint_args

BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)
_ids = itertools.count()


def call(agent, seconds=0, tool=None, args=None, parent=None, span=None):
    """One call `seconds` after BASE. `args` is a dict of arguments (or None for 'not given')."""
    return CallEvent(
        span_id=span or f"span-{next(_ids)}",
        agent_id=agent,
        timestamp=BASE + timedelta(seconds=seconds),
        parent_span_id=parent,
        tool_call=tool,
        args_hash=None if args is None else fingerprint_args(**args),
    )
