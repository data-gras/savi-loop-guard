"""
loop_guard/tool_names.py - fuzzy matching of tool names.

A stuck agent can dodge a naive "same tool" check by drifting between near-identical
names. Here search_web, search_web_v2 and searchWeb all count as the same tool.
"""
import re


def _tool_tokens(tool_name: str) -> "set[str]":
    """Split a tool name into lowercase word tokens and drop version suffixes (v1, v2, ...).

    'search_web_v2'         -> {'search', 'web'}
    'searchWeb'             -> {'search', 'web'}
    'github.search_issues'  -> {'github', 'search', 'issues'}
    """
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", tool_name)  # searchWeb -> "search Web"
    words = re.split(r"[^a-z0-9]+", spaced.lower())
    return {w for w in words if w and not re.fullmatch(r"v\d+", w)}


def _jaccard(set_a: set, set_b: set) -> float:
    """Token-level Jaccard similarity: shared tokens divided by all tokens."""
    if not set_a and not set_b:
        return 1.0
    union = set_a | set_b
    if not union:
        return 1.0
    return len(set_a & set_b) / len(union)


def _canonical_tool(tool_name: str, seen: "dict[str, set]", threshold: float) -> str:
    """Return the first-seen name that this tool name is 'the same as'.

    `seen` maps each canonical name to its tokens and is updated when a genuinely
    new tool shows up, so near-duplicate names collapse onto one representative.
    """
    tokens = _tool_tokens(tool_name)
    for canonical, canon_tokens in seen.items():
        if _jaccard(tokens, canon_tokens) >= threshold:
            return canonical
    seen[tool_name] = tokens
    return tool_name
