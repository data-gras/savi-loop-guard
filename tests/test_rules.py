"""Tool rules: a number cap, allowed domains and approval, in shadow and enforce, from Python or JSON."""
import asyncio
import json
import logging

import pytest

from loop_guard import LoopDetected, LoopGuard, LoopType, Rule, RuleBroken, load_rules, rule_from_dict
from tests.helpers import call
from tests.test_protect import ticking_clock


def make_guard(rules, mode="enforce", **options):
    return LoopGuard(mode=mode, rules=rules, clock=ticking_clock(60), **options)


def refund_tool(guard):
    @guard.protect(agent_id="support-bot")
    def refund(order_id, amount=0, currency="AUD"):
        return {"refunded": amount}
    return refund


# Number cap

def test_enforce_refuses_a_value_above_the_cap_and_allows_one_at_or_below_it():
    refund = refund_tool(make_guard([Rule.max("refund", "amount", 500)]))
    assert refund("o1", amount=500) == {"refunded": 500}
    assert refund("o2", amount=120.5) == {"refunded": 120.5}
    with pytest.raises(RuleBroken) as raised:
        refund("o3", amount=500.01)
    assert raised.value.loop_type == "over_max"
    assert str(raised.value).startswith("Rule broken (over_max): agent 'support-bot' called 'refund' with 'amount' above 500")


def test_a_broken_rule_is_still_a_loop_detected_so_existing_handlers_catch_it():
    refund = refund_tool(make_guard([Rule.max("refund", "amount", 500)]))
    with pytest.raises(LoopDetected):
        refund("o1", amount=900)


def test_positional_and_default_values_are_checked_too():
    guard = make_guard([Rule.max("refund", "amount", 500)])

    @guard.protect(agent_id="bot")
    def refund(order_id, amount=900):
        return amount

    with pytest.raises(RuleBroken):
        refund("o1", 901)               # positional
    with pytest.raises(RuleBroken):
        refund("o1")                    # the default is above the cap


@pytest.mark.parametrize("value", ["abc", None, float("nan"), float("inf"), True, [600], "", " "])
def test_a_value_the_guard_cannot_read_as_a_number_is_refused(value):
    refund = refund_tool(make_guard([Rule.max("refund", "amount", 500)]))
    with pytest.raises(RuleBroken) as raised:
        refund("o1", amount=value)
    assert "not a number the guard can read" in str(raised.value)


def test_numbers_sent_as_text_are_read():
    refund = refund_tool(make_guard([Rule.max("refund", "amount", 500)]))
    assert refund("o1", amount="499.99") == {"refunded": "499.99"}
    with pytest.raises(RuleBroken):
        refund("o2", amount=" 900 ")


def test_shadow_mode_runs_the_call_and_counts_what_it_would_have_refused(caplog):
    guard = make_guard([Rule.max("refund", "amount", 500)], mode="shadow")
    refund = refund_tool(guard)
    with caplog.at_level(logging.WARNING, logger="loop_guard"):
        assert refund("o1", amount=900) == {"refunded": 900}
    stats = guard.report().agents["support-bot"]
    assert (stats.refused, stats.would_refuse, stats.reasons["over_max"]) == (0, 1, 1)
    assert any("[SHADOW, not blocking]" in r.message and "above 500" in r.message for r in caplog.records)


def test_a_rule_can_stay_in_shadow_while_the_guard_enforces_and_the_other_way_round():
    refund = refund_tool(make_guard([Rule.max("refund", "amount", 500, mode="shadow")], mode="enforce"))
    assert refund("o1", amount=900) == {"refunded": 900}

    refund = refund_tool(make_guard([Rule.max("refund", "amount", 500, mode="enforce")], mode="shadow"))
    with pytest.raises(RuleBroken):
        refund("o1", amount=900)


def test_a_rule_only_applies_to_its_own_tool():
    guard = make_guard([Rule.max("refund", "amount", 500)])

    @guard.protect(agent_id="bot")
    def charge(amount):
        return amount

    assert charge(10_000) == 10_000


def test_async_tools_are_checked():
    guard = make_guard([Rule.max("refund", "amount", 500)])

    @guard.protect(agent_id="bot")
    async def refund(amount):
        return amount

    assert asyncio.run(refund(100)) == 100
    with pytest.raises(RuleBroken):
        asyncio.run(refund(900))


# Minimum: 0 unless set, so a negative amount cannot slip under a cap

@pytest.mark.parametrize("value", [-1, -50000, "-0.01", -0.5])
def test_a_negative_value_is_refused_by_default(value):
    refund = refund_tool(make_guard([Rule.max("refund", "amount", 5000)]))
    with pytest.raises(RuleBroken) as raised:
        refund("o1", amount=value)
    assert raised.value.loop_type == "below_min"
    assert "below 0" in str(raised.value)


def test_zero_is_allowed_by_default():
    refund = refund_tool(make_guard([Rule.max("refund", "amount", 5000)]))
    assert refund("o1", amount=0) == {"refunded": 0}


def test_min_none_allows_negative_values_and_a_set_min_is_kept():
    adjust = refund_tool(make_guard([Rule.max("refund", "amount", 50, min=None)]))
    assert adjust("o1", amount=-40) == {"refunded": -40}
    floor = refund_tool(make_guard([Rule.max("refund", "amount", 50, min=10)]))
    assert floor("o1", amount=10) == {"refunded": 10}
    with pytest.raises(RuleBroken):
        floor("o2", amount=9)


def test_a_negative_value_under_an_approval_rule_is_refused_without_asking():
    asked = []
    refund = refund_tool(make_guard([Rule.approval_above("refund", "amount", 200)],
                                    approver=lambda r: asked.append(r) or True))
    with pytest.raises(RuleBroken) as raised:
        refund("o1", amount=-500)
    assert raised.value.loop_type == "below_min" and asked == []


def test_shadow_mode_counts_a_negative_value_and_runs_the_call():
    guard = make_guard([Rule.max("refund", "amount", 5000)], mode="shadow")
    assert refund_tool(guard)("o1", amount=-50000) == {"refunded": -50000}
    assert guard.report().agents["support-bot"].would_refuse == 1


def test_min_loads_from_json_and_round_trips():
    rules = [rule_from_dict({"tool": "refund", "arg": "amount", "max": 500, "min": None}),
             rule_from_dict({"tool": "refund", "arg": "amount", "max": 500, "min": 5}),
             rule_from_dict({"tool": "refund", "arg": "amount", "max": 500})]
    assert [r.min for r in rules] == [None, 5, 0]
    assert "min" not in rules[2].as_dict()
    assert [rule_from_dict(r.as_dict()) for r in rules] == rules


# Allowed domains

DOMAINS = ["api.stripe.com", "example.com"]


def fetch_tool(guard):
    @guard.protect(agent_id="researcher")
    def fetch_url(url):
        return "page"
    return fetch_url


@pytest.mark.parametrize("url", [
    "https://api.stripe.com/v1/refunds",
    "https://EXAMPLE.com/a",                  # case does not matter
    "https://docs.example.com/x",             # a subdomain of an allowed domain
    "https://api.stripe.com:8443/v1",         # a port does not matter
    "https://api.stripe.com./v1",             # nor a trailing dot
])
def test_allowed_urls_pass(url):
    assert fetch_tool(make_guard([Rule.allowed_domains("fetch_url", "url", DOMAINS)]))(url) == "page"


@pytest.mark.parametrize("url", [
    "https://evil.com/",
    "https://notexample.com/",                 # ends with an allowed name but is another domain
    "https://api.stripe.com.evil.com/",        # an allowed name used as a subdomain of another domain
    "https://api.stripe.com@evil.com/",        # user@host: the request goes to evil.com
    "https://evil.com\\@api.stripe.com/",     # urlsplit says api.stripe.com, requests connects to evil.com
    "https://evil.com\\\\@api.stripe.com/",
    "https://evil.com/\\api.stripe.com",      # a backslash anywhere is refused
    "https://user@api.stripe.com/",            # any user@ part is refused, even before an allowed host
    "https://evil.com\t@api.stripe.com/",      # urlsplit drops the tab; refuse rather than guess
    "https://evil.com\n.api.stripe.com/",
    "https://api.stripe.com /v1",
    "https://api.stripe.com\x00.evil.com/",
    "ftp://api.stripe.com/file",               # only http and https
    "file://api.stripe.com/etc/passwd",
    "javascript://api.stripe.com/%0aalert(1)",
    "api.stripe.com/v1",                       # no scheme, so no host the guard can trust
    "",
    None,
    12345,
    ["https://api.stripe.com/", "https://evil.com/"],   # a list is allowed only if every URL is
])
def test_urls_outside_the_allowed_domains_are_refused(url):
    with pytest.raises(RuleBroken) as raised:
        fetch_tool(make_guard([Rule.allowed_domains("fetch_url", "url", DOMAINS)]))(url)
    assert raised.value.loop_type == "domain_not_allowed"


# Approval

def test_an_approved_call_runs_and_the_approver_sees_the_arguments(tmp_path):
    seen = []
    log = tmp_path / "audit.jsonl"
    guard = make_guard([Rule.approval_above("refund", "amount", 200)],
                       approver=lambda request: seen.append(request) or True, audit_path=str(log))
    refund = refund_tool(guard)
    assert refund("o1", amount=350) == {"refunded": 350}
    assert seen[0]["arguments"] == {"order_id": "o1", "amount": 350, "currency": "AUD"}
    assert seen[0]["tool"] == "refund" and seen[0]["rule"] == "refund.amount approval_above"
    records = [json.loads(line) for line in log.read_text().splitlines()]
    assert {"kind": "approval", "approved": True, "asked": True} == {k: records[0][k] for k in ("kind", "approved", "asked")}
    assert guard.report().agents["support-bot"].would_refuse == 0


def test_below_the_threshold_the_approver_is_not_asked():
    asked = []
    refund = refund_tool(make_guard([Rule.approval_above("refund", "amount", 200)],
                                    approver=lambda r: asked.append(r) or True))
    refund("o1", amount=200)
    assert asked == []


@pytest.mark.parametrize("answer", [False, None, "yes", 1])
def test_anything_but_true_from_the_approver_refuses_the_call(answer):
    refund = refund_tool(make_guard([Rule.approval_above("refund", "amount", 200)], approver=lambda r: answer))
    with pytest.raises(RuleBroken) as raised:
        refund("o1", amount=350)
    assert raised.value.loop_type == "needs_approval"


def test_an_approver_that_fails_refuses_the_call():
    def broken(request):
        raise TimeoutError("approval service down")
    refund = refund_tool(make_guard([Rule.approval_above("refund", "amount", 200)], approver=broken))
    with pytest.raises(RuleBroken):
        refund("o1", amount=350)


def test_with_no_approver_the_call_is_refused_and_the_guard_says_so_at_start(caplog):
    with caplog.at_level(logging.WARNING, logger="loop_guard"):
        refund = refund_tool(make_guard([Rule.approval_above("refund", "amount", 200)]))
    assert any("approval rule but no approver" in r.message for r in caplog.records)
    with pytest.raises(RuleBroken):
        refund("o1", amount=350)


def test_in_shadow_mode_nobody_is_asked_and_the_call_runs():
    asked = []
    refund = refund_tool(make_guard([Rule.approval_above("refund", "amount", 200)], mode="shadow",
                                    approver=lambda r: asked.append(r) or False))
    assert refund("o1", amount=350) == {"refunded": 350}
    assert asked == []


def test_nobody_is_asked_to_approve_a_call_another_rule_refuses():
    asked = []
    refund = refund_tool(make_guard([Rule.approval_above("refund", "amount", 200), Rule.max("refund", "amount", 500)],
                                    approver=lambda r: asked.append(r) or True))
    with pytest.raises(RuleBroken) as raised:
        refund("o1", amount=900)
    assert raised.value.loop_type == "over_max" and asked == []


# Keeping argument values out of logs, alerts and the audit file

def test_values_stay_out_of_logs_alerts_and_the_audit_file_unless_asked(tmp_path, caplog):
    alerts, log = [], tmp_path / "audit.jsonl"
    guard = make_guard([Rule.max("refund", "amount", 500), Rule.allowed_domains("fetch_url", "url", DOMAINS)],
                       notifiers=[alerts.append], audit_path=str(log))
    guard.alerter.background = False
    refund, fetch_url = refund_tool(guard), fetch_tool(guard)
    with caplog.at_level(logging.WARNING, logger="loop_guard"):
        with pytest.raises(RuleBroken):
            refund("o1", amount=987654.25)
        with pytest.raises(RuleBroken):
            fetch_url("https://private-customer-host.example.net/acct/12345")
    written = log.read_text() + json.dumps(alerts) + " ".join(r.getMessage() for r in caplog.records)
    for secret in ("987654", "private-customer-host", "12345"):
        assert secret not in written
    assert {a["event_type"] for a in alerts} == {"rule_broken"}


def test_show_value_puts_the_value_in_the_message():
    refund = refund_tool(make_guard([Rule.max("refund", "amount", 500, show_value=True)]))
    with pytest.raises(RuleBroken) as raised:
        refund("o1", amount=987)
    assert "(value 987)" in str(raised.value) and raised.value.details["value"] == 987


def test_each_rule_is_audited_on_its_own_inside_the_cooldown(tmp_path):
    log = tmp_path / "audit.jsonl"
    guard = make_guard([Rule.max("refund", "amount", 500), Rule.max("refund", "fee", 50)], audit_path=str(log))

    @guard.protect(agent_id="bot")
    def refund(amount, fee):
        return amount

    for kwargs in ({"amount": 900, "fee": 1}, {"amount": 1, "fee": 90}):
        with pytest.raises(RuleBroken):
            refund(**kwargs)
    rules = [json.loads(line)["details"]["rule"] for line in log.read_text().splitlines()]
    assert rules == ["refund.amount max", "refund.fee max"]


# Setting rules up

def test_rules_load_from_json(tmp_path):
    path = tmp_path / "rules.json"
    path.write_text(json.dumps([
        {"tool": "refund", "arg": "amount", "max": 500},
        {"tool": "fetch_url", "arg": "url", "allowed_domains": DOMAINS, "mode": "shadow"},
        {"tool": "refund", "arg": "amount", "approval_above": 200, "show_value": True},
    ]))
    rules = load_rules(str(path))
    assert [r.kind for r in rules] == ["max", "allowed_domains", "approval_above"]
    assert rules[1].mode == "shadow" and rules[2].show_value
    assert [rule_from_dict(r.as_dict()) for r in rules] == rules


@pytest.mark.parametrize("spec, message", [
    ({"tool": "refund", "arg": "amount", "max": 500, "maximum": 9}, "unknown rule field"),
    ({"tool": "refund", "arg": "amount"}, "exactly one of"),
    ({"tool": "refund", "arg": "amount", "max": 500, "approval_above": 200}, "exactly one of"),
    ({"tool": "refund", "arg": "amount", "max": "lots"}, "needs a number"),
    ({"tool": "refund", "arg": "amount", "max": float("nan")}, "needs a number"),
    ({"tool": "fetch", "arg": "url", "allowed_domains": []}, "at least one domain"),
    ({"tool": "fetch", "arg": "url", "allowed_domains": "example.com"}, "must be a list"),
    ({"tool": "", "arg": "amount", "max": 5}, "tool name"),
    ({"tool": "refund", "arg": "amount", "max": 5, "mode": "block"}, "rule mode"),
    ({"tool": "refund", "arg": "amount", "max": 5, "min": 10}, "no larger than"),
    ({"tool": "refund", "arg": "amount", "max": 5, "min": "low"}, "no larger than"),
    ({"tool": "fetch", "arg": "url", "allowed_domains": ["example.com"], "min": 0}, "number rules"),
])
def test_a_bad_rule_is_refused_when_it_is_made(spec, message):
    with pytest.raises(ValueError, match=message):
        rule_from_dict(spec)


def test_a_rule_naming_an_argument_the_tool_lacks_fails_at_decoration():
    guard = make_guard([Rule.max("refund", "amout", 500)])     # typo
    with pytest.raises(ValueError, match="has no such parameter"):
        refund_tool(guard)


def test_a_tool_taking_keyword_arguments_is_checked_by_name():
    guard = make_guard([Rule.max("refund", "amount", 500)])

    @guard.protect(agent_id="bot")
    def refund(**fields):
        return fields

    with pytest.raises(RuleBroken):
        refund(amount=900)


def test_without_arguments_the_rules_cannot_run_and_the_guard_warns_once(caplog):
    guard = make_guard([Rule.max("refund", "amount", 500)])
    with caplog.at_level(logging.WARNING, logger="loop_guard"):
        for second in range(2):
            assert guard.check_call(call("bot", second, tool="refund", args={"amount": 900})).allowed
    assert sum("was given no arguments" in r.message for r in caplog.records) == 1
    decision = guard.check_call(call("bot", 5, tool="refund", args={"amount": 900}), arguments={"amount": 900})
    assert not decision.allowed and decision.blocking_trip.kind == LoopType.OVER_MAX


def test_rules_can_be_changed_while_running_and_the_change_is_audited(tmp_path):
    log = tmp_path / "audit.jsonl"
    guard = make_guard([], audit_path=str(log))
    refund = refund_tool(guard)
    assert refund("o1", amount=900) == {"refunded": 900}
    guard.update_rules([Rule.max("refund", "amount", 500)], actor="ops@example")
    with pytest.raises(RuleBroken):
        refund("o2", amount=900)
    change = json.loads(log.read_text().splitlines()[0])
    assert change["kind"] == "rules_changed" and change["actor"] == "ops@example"
    assert change["changes"]["rules"] == [[], [{"tool": "refund", "arg": "amount", "max": 500}]]
    with pytest.raises(TypeError):
        guard.update_rules([{"tool": "refund", "arg": "amount", "max": 1}], actor="ops@example")
