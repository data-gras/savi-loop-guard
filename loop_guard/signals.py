"""
loop_guard/signals.py - flags that come from WHO called WHOM (the call chain), not from counting.

These are record-only signals: they never refuse a call. They need `parent_span_id`
on events, which SAVI's SpanContext (or your own tracing) provides.
"""
from loop_guard.decisions import LoopType, make_trip
from loop_guard.limits import Limits

MAX_HOPS = 50  # safety stop when walking up a chain of parents


def _ancestor_agents(parent_id, spans: dict) -> "list[str]":
    """Agent ids of this call's ancestors, nearest first (parent, grandparent, ...).

    `spans` maps span_id -> (agent_id, parent_span_id). A visited set protects against
    a malformed trace that points back at itself.
    """
    chain, seen = [], set()
    while parent_id and parent_id in spans and parent_id not in seen and len(chain) < MAX_HOPS:
        seen.add(parent_id)
        agent_id, parent_id = spans[parent_id]
        chain.append(agent_id)
    return chain


def ancestry_signals(event, spans: dict, limits: Limits, enforce: bool) -> list:
    """Spot an agent calling itself too deeply, or two agents calling each other."""
    if not event.agent_id or not event.parent_span_id:
        return []
    chain = _ancestor_agents(event.parent_span_id, spans)
    trips = []

    depth = chain.count(event.agent_id)
    if depth >= limits.max_recursion_depth:
        trips.append(make_trip(
            LoopType.RECURSIVE_CALLS, event.agent_id,
            f"agent '{event.agent_id}' is nested {depth} levels deep inside its own calls",
            enforce, refuses=False, depth=depth,
        ))

    # Parent is a different agent, and this agent is somewhere further up: A -> B -> A.
    if chain and chain[0] != event.agent_id and event.agent_id in chain:
        path = list(reversed(chain)) + [event.agent_id]
        trips.append(make_trip(
            LoopType.AGENTS_PING_PONG, event.agent_id,
            f"agents are calling each other: {' -> '.join(path)}",
            enforce, refuses=False, path=path,
        ))
    return trips
