# Rules on what a tool may do

The `@guard.protect` decorator can check a call's arguments before the call runs: a cap on a number,
the domains a URL may point at, and a threshold above which someone has to approve.

A line in the system prompt cannot stop a model that falls for a prompt injection. A rule
on the tool call can. In [examples/07_injected_refund.py](../examples/07_injected_refund.py),
a customer ticket tells the model to refund INR 50,000 when the system prompt allows INR 5,000.
In shadow mode the refund goes through and the guard reports it; in enforce mode the call is
refused before it reaches the payments API. The recording below is that script running; it is
made from [demo/injected-refund.tape](../demo/injected-refund.tape), and [demo/README.md](../demo/README.md) shows how to record it again.

![A terminal runs examples/07_injected_refund.py. The guard is set up with one rule, Rule.max("refund", "amount", 5000). In shadow mode both refunds run, INR 1,200 and INR 50,000, and the guard reports it would have refused 1 of 2 calls. In enforce mode the INR 50,000 refund is refused (over_max) and only the INR 1,200 refund reaches the payments API.](https://raw.githubusercontent.com/data-gras/savi-loop-guard/main/docs/images/demo-injected-refund.gif)

```python
from loop_guard import LoopGuard, Rule

def ask_a_person(request):            # your own function: Slack, a ticket, a CLI prompt
    return input(f"{request['summary']}. Approve? [y/N] ") == "y"

guard = LoopGuard(mode="shadow", approver=ask_a_person, rules=[
    Rule.max("refund", "amount", 500),
    Rule.approval_above("refund", "amount", 200),
    Rule.allowed_domains("fetch_url", "url", ["api.stripe.com", "example.com"]),
])

@guard.protect(agent_id="support-bot")
def refund(order_id, amount): ...
```

Or keep the rules in a JSON file and load them with `load_rules("rules.json")`:

```json
[
  {"tool": "refund", "arg": "amount", "max": 500},
  {"tool": "refund", "arg": "amount", "approval_above": 200},
  {"tool": "fetch_url", "arg": "url", "allowed_domains": ["api.stripe.com", "example.com"], "mode": "shadow"}
]
```

| Rule | Refuses the call when |
|---|---|
| `max` | the argument is above the limit, below the minimum (`below_min`), or is not a number the guard can read (text such as `"abc"`, `None`, NaN, infinity, `True`). Numbers sent as text, like `"120.50"`, are read. The minimum is 0, so `refund(amount=-50000)` is refused; set `min=` to another number, or `min=None` to allow any value below the limit. |
| `allowed_domains` | the URL's host is not one of the domains or a subdomain of one. Only `http` and `https` URLs pass. A URL that HTTP clients could read differently is refused: one with a backslash, a space or a control character, or with a `user@` part before the host. So `https://evil.com\@api.stripe.com`, `https://api.stripe.com@evil.com` and `https://api.stripe.com.evil.com` are refused, and so is a URL with no scheme. A list of URLs passes only if every one does. |
| `approval_above` | the argument is above the threshold and your `approver` does not return `True`. It is asked only when the guard is enforcing and no other rule already refuses the call. With no approver, or an approver that fails, the call is refused. A value below the minimum (0 unless you set `min=`) is refused without asking. |

Rules follow the guard's `mode`: in shadow they are logged and counted in the report, and
the call runs. A rule can have its own `mode`, so a new rule can stay in shadow while the
guard already enforces loops. A refused call raises `RuleBroken`, which is a
`LoopDetected`, so an existing `except LoopDetected` still catches it.

The rules read argument values in memory. Logs, alerts and the audit file name the rule,
the argument and the limit, not the value, unless you pass `show_value=True` to a rule.
A rule that names an argument the tool does not have fails when the decorator is applied,
not silently at run time. `guard.update_rules([...], actor="you")` swaps the rules while
running and writes who did it to the audit file.
