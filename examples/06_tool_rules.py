"""
06 - Rules on what a tool may do: a refund cap, approval above a threshold, allowed domains.

    python examples/06_tool_rules.py

Shadow first: the rules are counted, nothing is refused. Then the same guard enforces.
The approver here is a stand-in that approves up to 400; yours might post to Slack and wait.
"""
import logging

from loop_guard import LoopGuard, Rule, RuleBroken

logging.getLogger("loop_guard").setLevel(logging.ERROR)   # keep the example's output short


def approver(request):
    amount = request["arguments"]["amount"]
    print(f"    approver asked about a refund of {amount}: {'yes' if amount <= 400 else 'no'}")
    return amount <= 400


guard = LoopGuard(mode="shadow", approver=approver, rules=[
    Rule.max("refund", "amount", 500),
    Rule.approval_above("refund", "amount", 200),
    Rule.allowed_domains("fetch_url", "url", ["api.stripe.com"]),
])
refunded = []


@guard.protect(agent_id="support-bot")
def refund(order_id, amount):
    refunded.append(amount)
    return "refunded"


@guard.protect(agent_id="support-bot")
def fetch_url(url):
    return "page"


def agent():
    attempts = [(refund, ("A-1", 150)), (refund, ("A-2", 350)), (refund, ("A-3", 450)), (refund, ("A-4", 900)),
                (fetch_url, ("https://api.stripe.com/v1/charges",)), (fetch_url, ("https://api.stripe.com@evil.example/",))]
    for tool, args in attempts:
        try:
            tool(*args)
            print(f"  {tool.__name__}{args}: ran")
        except RuleBroken as stop:
            print(f"  {tool.__name__}{args}: refused ({stop.loop_type})")


print("Shadow mode: every call runs, the report counts what the rules would have refused")
agent()
print(f"  would have refused {guard.report().agents['support-bot'].would_refuse} of 6 calls")

refunded.clear()
guard.set_mode("enforce", actor="you")
print("Enforce mode")
agent()
print(f"  refunds that ran: {refunded}")
