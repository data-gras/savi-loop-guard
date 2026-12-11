# Reference

## When a call is refused

In `enforce` mode a refused call raises `LoopDetected`. Catch it like any exception:

```python
from loop_guard import LoopDetected

try:
    search_web("AI news")
except LoopDetected as e:
    print(e)              # Loop detected (structural_loop): agent 'support-bot' called 'search_web' with the same arguments 6 times, with no results recorded (limit 5)
    print(e.loop_type)    # "structural_loop", stable and safe to branch on
    print(e.details)      # the numbers behind it
```

## Settings

```python
LoopGuard(
    mode="shadow",                  # "shadow" or "enforce"
    velocity_call_limit=20,         # allowed range 2-10,000
    velocity_window_seconds=30,     # allowed range 5-300
    pause_seconds=120,              # allowed range 30-3,600
    structural_call_limit=5,
    repeat_window_seconds=3600,     # how far back identical calls are remembered
    max_steps=None,                 # e.g. 50
    max_cost_usd=None,              # e.g. 5.00 (needs add_spend or cost_of, see below)
    preset="balanced",              # or "strict": refuse a tool called over 5 times an hour with no arguments
    name_only_call_limit=None,      # no arguments given: refuse above this many calls an hour (warns at half)
    same_result_limit=5,            # identical results in a row that count as "not changing"; None = off, no hashing
    same_result_action="signal",    # or "refuse"
    fail_open=True,                 # if the guard itself breaks: let calls through (True) or refuse (False)
)
```

Every setting is checked when you set it, with a plain error message. Change them
while running, with the person responsible recorded in the audit trail:

```python
guard.update_limits(actor="alice", velocity_call_limit=50)
guard.set_mode("enforce", actor="alice")
```

**Slow loops:** a loop that repeats the same call every few minutes, getting the same
answer, is caught at the 6th call. With no arguments given it is warned about, not refused.
Repeats count only inside `repeat_window_seconds` (1 hour); raise it for slower loops.
For unattended runs, a cost cap is the backstop that catches what the rules miss.

## Cost caps and the "what would it have saved" report

Tell the guard what a call cost and it can stop a run at a budget, and tell you what
shadow mode would have saved:

```python
@guard.protect(agent_id="support-bot", cost_of=lambda reply: reply.usage_usd)
def call_llm(prompt): ...
```

(Or call `guard.add_spend("support-bot", cost_usd, tokens_out)` yourself.) Then
`guard.report()` shows per-agent calls, refusals, spend and **avoidable** spend: the cost
of calls the guard would have refused. `guard.call_tree()` prints who called whom, with
flagged calls marked.

## Alerts and audit trail

```python
from loop_guard import LoopGuard, alerts

guard = LoopGuard(
    notifiers=[
        alerts.slack("https://hooks.slack.com/services/..."),
        alerts.pagerduty("YOUR_ROUTING_KEY"),
        alerts.webhook("https://example.com/hook", secret="..."),   # body signed with HMAC-SHA256
        # alerts.email(...), or any function that takes one dict
    ],
    audit_path="loop_guard_audit.jsonl",
    audit_secret="...",                                             # signs every audit line
)
```

- Alerts are the only part of the package that uses the network, and only for the notifiers you list.
- Alerts are sent on a background thread, so a slow endpoint never slows your agent.
- A failing notifier is logged and ignored. It cannot break your agent.
- One loop is one alert: the same agent and rule alert, log and audit at most once per
  `alert_cooldown_seconds` (300). `report()` still counts every occurrence.
- The alert body is a plain dict (`event_type`, `severity`, `summary`, `occurred_at`, `metadata`). In shadow
  mode `severity` is `info` and the summary says nothing was blocked.
- Webhook receivers can check a delivery with `alerts.verify_signature(body, header, secret)`.
- The audit file is JSON lines: every flag, every limit or mode change (with who made it), every
  reset. With `audit_secret`, `loop_guard.audit.verify_line(line, secret)` detects an edited line.

## Without the decorator

If you would rather feed events yourself:

```python
from datetime import datetime, timezone
from loop_guard import LoopGuard, CallEvent, fingerprint_args

guard = LoopGuard(mode="enforce")

decision = guard.check_call(CallEvent(
    span_id="call-1",
    agent_id="doc-extractor",
    timestamp=datetime.now(timezone.utc),
    tool_call="search_web",
    args_hash=fingerprint_args(query="AI news"),
    parent_span_id=None,        # set this to enable call_tree() and the nesting signals
))
if not decision.allowed:
    ...                          # decision.blocking_trip.summary says why
```

To check tool rules here too, pass the call's arguments by name:
`guard.check_call(event, arguments={"query": "AI news"})`. Without them, rules for that tool
are skipped and the guard logs a warning once.

`check_call()` obeys `mode`. `check_before_call(event)` always refuses by raising
`LoopDetected`, and `record()` plus `check()` is the original passive audit of remembered
history. Start a fresh run with `guard.reset("doc-extractor")`; lift a pause early with
`guard.resume("doc-extractor")`. After the call, `guard.record_result("doc-extractor",
"search_web", result, args_hash=...)` tells the guard what came back, so a repeat that is
getting new answers is not refused (the decorator does this for you; only a short hash of
the result is kept).
