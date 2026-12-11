"""
loop_guard/rules.py - rules on what a tool call may do, checked before the call runs.

    guard = LoopGuard(mode="shadow", rules=[
        Rule.max("refund", "amount", 500),
        Rule.allowed_domains("fetch_url", "url", ["api.stripe.com"]),
        Rule.approval_above("refund", "amount", 200),
    ])

Or from a JSON file with load_rules("rules.json"). A rule follows the guard's mode unless
it is given its own, so a new rule can stay in shadow while the guard enforces loops.

The rules read argument values in memory only. Logs, alerts and the audit file name the
rule, the argument and the limit, never the value, unless the rule says show_value=True.
"""
import json
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Optional
from urllib.parse import urlsplit

from loop_guard.decisions import LoopType, Trip, make_trip

KINDS = ("max", "allowed_domains", "approval_above")
_MODES = (None, "shadow", "enforce")


@dataclass(frozen=True)
class Rule:
    kind: str
    tool: str
    arg: str
    limit: Optional[float] = None
    domains: "tuple[str, ...]" = field(default_factory=tuple)
    mode: Optional[str] = None        # None = follow the guard's mode
    show_value: bool = False          # put the argument's value in logs, alerts and the audit file
    name: str = ""                    # how logs and the audit file refer to this rule
    min: Optional[float] = 0          # number rules refuse values below this; None allows any

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"rule kind must be one of {KINDS} (got {self.kind!r})")
        if not self.tool or not self.arg:
            raise ValueError("a rule needs a tool name and an argument name")
        if self.mode not in _MODES:
            raise ValueError(f"rule mode must be 'shadow', 'enforce' or None (got {self.mode!r})")
        if self.kind == "allowed_domains":
            domains = tuple(_clean_host(d) for d in self.domains)
            if not domains or not all(domains):
                raise ValueError(f"rule {self.tool}.{self.arg}: allowed_domains needs at least one domain")
            object.__setattr__(self, "domains", domains)
            object.__setattr__(self, "min", None)
        else:
            if _number(self.limit) is None:
                raise ValueError(f"rule {self.tool}.{self.arg}: {self.kind} needs a number (got {self.limit!r})")
            if self.min is not None:
                low = _number(self.min)
                if low is None or low > _number(self.limit):
                    raise ValueError(f"rule {self.tool}.{self.arg}: min must be a number no larger than "
                                     f"{self.limit}, or None (got {self.min!r})")
        if not self.name:
            object.__setattr__(self, "name", f"{self.tool}.{self.arg} {self.kind}")

    @classmethod
    def max(cls, tool: str, arg: str, limit: float, **options) -> "Rule":
        """Refuse the call when `arg` is above `limit`, below `min` (0 by default), or not a readable number."""
        return cls("max", tool, arg, limit=limit, **options)

    @classmethod
    def allowed_domains(cls, tool: str, arg: str, domains: "list[str]", **options) -> "Rule":
        """Refuse the call unless the URL in `arg` is on one of `domains` or a subdomain of one."""
        return cls("allowed_domains", tool, arg, domains=tuple(domains), **options)

    @classmethod
    def approval_above(cls, tool: str, arg: str, limit: float, **options) -> "Rule":
        """Above `limit`, the call runs only if the guard's approver says yes."""
        return cls("approval_above", tool, arg, limit=limit, **options)

    def check(self, agent_id: str, arguments: dict, guard_enforces: bool) -> Optional[Trip]:
        """A Trip if this call breaks the rule, else None. A rule never sees a call to another tool."""
        if self.arg not in arguments:
            return None
        value = arguments[self.arg]
        enforce = guard_enforces if self.mode is None else self.mode == "enforce"
        shown = f" (value {value!r})" if self.show_value else ""
        details = {"rule": self.name, "tool": self.tool, "arg": self.arg}
        if self.show_value:
            details["value"] = value

        if self.kind == "allowed_domains":
            hosts = [_host(v) for v in (value if isinstance(value, (list, tuple)) else [value])]
            if hosts and all(h and self._allows(h) for h in hosts):
                return None
            return make_trip(LoopType.DOMAIN_NOT_ALLOWED, agent_id,
                             f"agent '{agent_id}' called '{self.tool}' with a '{self.arg}' outside the allowed "
                             f"domains ({', '.join(self.domains)}){shown}", enforce,
                             allowed_domains=list(self.domains), **details)

        number = _number(value)
        limit = _number(self.limit)
        low = _number(self.min)
        if number is not None and low is not None and number < low:
            return make_trip(LoopType.BELOW_MIN, agent_id,
                             f"agent '{agent_id}' called '{self.tool}' with '{self.arg}' below {self.min} "
                             f"(the rule's minimum){shown}", enforce, minimum=self.min, **details)
        if number is not None and number <= limit:
            return None
        reason = f"above {self.limit}" if number is not None else "not a number the guard can read"
        if self.kind == "max":
            return make_trip(LoopType.OVER_MAX, agent_id,
                             f"agent '{agent_id}' called '{self.tool}' with '{self.arg}' {reason} (limit "
                             f"{self.limit}){shown}", enforce, limit=self.limit, **details)
        return make_trip(LoopType.NEEDS_APPROVAL, agent_id,
                         f"agent '{agent_id}' called '{self.tool}' with '{self.arg}' {reason}, which needs "
                         f"approval (threshold {self.limit}){shown}", enforce, limit=self.limit, **details)

    def _allows(self, host: str) -> bool:
        return any(host == d or host.endswith("." + d) for d in self.domains)

    def as_dict(self) -> dict:
        out = {"tool": self.tool, "arg": self.arg}
        out[self.kind] = list(self.domains) if self.kind == "allowed_domains" else self.limit
        if self.kind != "allowed_domains" and self.min != 0:
            out["min"] = self.min
        if self.mode is not None:
            out["mode"] = self.mode
        if self.show_value:
            out["show_value"] = True
        return out


def rule_from_dict(spec: dict) -> Rule:
    """One rule from JSON: {"tool": "refund", "arg": "amount", "max": 500}, with optional "mode", "show_value" and "min"."""
    known = set(KINDS) | {"tool", "arg", "mode", "show_value", "name", "min"}
    unknown = set(spec) - known
    if unknown:
        raise ValueError(f"unknown rule field(s) {sorted(unknown)} in {spec}")
    kinds = [k for k in KINDS if k in spec]
    if len(kinds) != 1:
        raise ValueError(f"a rule needs exactly one of {KINDS} (got {kinds or 'none'}) in {spec}")
    kind = kinds[0]
    options = {k: spec[k] for k in ("mode", "show_value", "name") if k in spec}
    if kind == "allowed_domains":
        if not isinstance(spec[kind], list):
            raise ValueError(f"allowed_domains must be a list in {spec}")
        if "min" in spec:
            raise ValueError(f"min applies to number rules, not allowed_domains, in {spec}")
        return Rule(kind, spec.get("tool", ""), spec.get("arg", ""), domains=tuple(spec[kind]), **options)
    if "min" in spec:
        options["min"] = spec["min"]
    return Rule(kind, spec.get("tool", ""), spec.get("arg", ""), limit=spec[kind], **options)


def load_rules(path: str) -> "list[Rule]":
    """Rules from a JSON file holding a list of rule objects (see rule_from_dict)."""
    with open(path, encoding="utf-8") as f:
        specs = json.load(f)
    if not isinstance(specs, list):
        raise ValueError(f"{path} must hold a JSON list of rules")
    return [rule_from_dict(s) for s in specs]


def _number(value) -> Optional[Decimal]:
    """A finite number, or None. Accepts int, float, Decimal and numeric strings; refuses bools, NaN and infinity."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = Decimal(value.strip()) if isinstance(value, str) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return number if number.is_finite() else None


def _host(url) -> Optional[str]:
    """The host of an http(s) URL, lower-case, or None when the URL is one HTTP clients may read differently."""
    if not isinstance(url, str):
        return None
    url = url.strip()
    # urlsplit reads https://evil.com\@ok.com as ok.com, but requests connects to evil.com.
    if any(c == "\\" or c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or "@" in parts.netloc:
        return None
    return _clean_host(host) if host else None


def _clean_host(host) -> str:
    return str(host).strip().lower().rstrip(".") if host else ""
