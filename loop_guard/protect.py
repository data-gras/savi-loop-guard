"""
loop_guard/protect.py - guard a function with one line.

    guard = LoopGuard(mode="shadow")

    @guard.protect(agent_id="support-bot")
    def refund(order_id, amount): ...

Works for normal and async functions. The tool name is the function name, and the
call's arguments are fingerprinted so "same tool, same arguments" can be told apart
from "same tool, different arguments". Only a short hash is kept, never the arguments.
"""
import functools
import hashlib
import inspect
import json
import logging
import uuid

from loop_guard.decisions import LoopDetected

logger = logging.getLogger("loop_guard")


def fingerprint_args(*args, **kwargs) -> str:
    """A short, stable hash of a call's arguments. Same arguments, same hash.

    Values JSON cannot represent fall back to repr(); for objects whose repr
    contains a memory address this can only miss a repeat, never invent one.
    """
    raw = json.dumps([args, kwargs], sort_keys=True, default=repr)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def protect(guard, agent_id: str, *, tool=None, cost_of=None):
    """Decorator factory. `cost_of(result)` may return the call's cost in USD, or (usd, output_tokens)."""
    from loop_guard.detector import CallEvent  # imported here because detector imports this module

    def decorator(fn):
        name = tool or fn.__name__

        def before(args, kwargs) -> str:
            """Ask the guard first. Raises LoopDetected only if the guard is enforcing and says no."""
            args_hash = fingerprint_args(*args, **kwargs)
            event = CallEvent(
                span_id=uuid.uuid4().hex, agent_id=agent_id, timestamp=guard.clock(),
                tool_call=name, args_hash=args_hash,
            )
            trip = guard.check_call(event).blocking_trip
            if trip:
                raise LoopDetected(trip.kind.value, trip.details, trip.summary)
            return args_hash

        def after(result, args_hash: str) -> None:
            """Tell the guard what the call returned and cost, if we know. Never breaks the caller."""
            guard.record_result(agent_id, name, result, args_hash=args_hash)
            if cost_of is None:
                return
            try:
                value = cost_of(result)
                usd, tokens = value if isinstance(value, tuple) else (value, 0)
                guard.add_spend(agent_id, usd, tokens)
            except Exception:
                logger.warning("loop-guard could not read the cost of '%s'", name, exc_info=True)

        if inspect.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def async_wrapper(*args, **kwargs):
                args_hash = before(args, kwargs)
                result = await fn(*args, **kwargs)
                after(result, args_hash)
                return result
            return async_wrapper

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            args_hash = before(args, kwargs)
            result = fn(*args, **kwargs)
            after(result, args_hash)
            return result
        return wrapper

    return decorator
