# savi-loop-guard

[![tests](https://github.com/data-gras/savi-loop-guard/actions/workflows/test.yml/badge.svg)](https://github.com/data-gras/savi-loop-guard/actions/workflows/test.yml)

**Stop an AI agent that is stuck in a loop before it burns your budget, and refuse tool calls that break your rules.**
Zero dependencies. No account, no API key, and nothing is sent over the network
unless you switch on an alert. Starts in
*shadow mode*, so you can see what it would block before it blocks anything.

An agent that retries the same failing call, or fires hundreds of tool calls
a minute, can run up a large LLM bill overnight. A line in the system prompt
saying "don't loop" cannot stop it; a check that sits in front of the tool call can.

![How savi-loop-guard works: an agent's tool call passes through the guard, which checks a speed limit (calls per time window), repeated calls with the same tool and arguments, step and cost caps, behaviour signals (spikes, hammering, circular calls) and tool rules (limits per tool, or hold for approval). If no rule is broken the call runs. If one is, enforce mode refuses it before it runs, or asks a person to approve; shadow mode, the default, only logs it. Reports show calls, refusals, spend and avoidable spend; an optional signed audit log records flags and changes; alerts go to Slack, PagerDuty, a webhook or email.](https://raw.githubusercontent.com/data-gras/savi-loop-guard/main/docs/images/loop-guard-overview.png)

---

## Try it

[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/data-gras/savi-loop-guard)
No install needed: that button opens a ready-to-run browser workspace. When its terminal is ready,
type `savi-loop-guard demo` and press Enter. Or on your own machine:

```bash
pip install savi-loop-guard
savi-loop-guard demo
```

The demo needs no keys and does not wait: it simulates three agents on a fake clock.

```
STEP 1 - SHADOW mode (the default): the guard watches and reports, nothing is blocked
  healthy-reader    8 calls   would block: 0   (no false alarms)
  stuck-searcher    8 calls   would block: 3   first at call 6: agent 'stuck-searcher' called 'search_web' with the same arguments 6 times, the last 5 with the same result (limit 5)
  runaway-burst    26 calls   would block: 5   first at call 21: agent 'runaway-burst' made 21 calls in 8s (limit 20 per 30s); paused for 120s

STEP 2 - ENFORCE mode: the same traffic, now the guard refuses calls
  ...
  The pause cleared by itself: runaway-burst's call 26, 130 seconds later, was allowed.
```

The dollar figures in the demo are a projection, and the demo says so. Each call is priced
at $0.148, the median cost of one tool call in public Claude Code runs on Claude Opus 4.5
at Anthropic's list price, or $0.019 if every input token were cached. At that price the 8
calls the guard would refuse cost $1.18, and a loop like the stuck searcher's, one call
every 4 seconds, costs about $133 an hour ($17 cached). The method is in
[evidence/README.md](evidence/README.md#cost-per-tool-call).

The healthy agent reads eight *different* files and is never touched. The stuck one
runs the *same* search again and again, gets the same answer every time, and is caught.

**Then try it on your own traffic.** Replay a recorded trace (one JSON object per line) through
the guard in shadow mode, and see what it would have caught and what it would have saved:

```bash
savi-loop-guard replay --sample                        # a small synthetic trace that ships with the package
savi-loop-guard replay your_trace.jsonl                # your own: needs agent_id, tool, timestamp
```

Arguments are fingerprinted locally and never printed. A day of traffic replays in seconds,
because the guard reads the timestamps in the file instead of waiting. The file format and
options are in [examples/README.md](examples/README.md); seven runnable examples live there too.

---

## Use it in your agent (10 lines)

```python
from loop_guard import LoopGuard

guard = LoopGuard(mode="shadow")        # shadow = watch and report, never block

@guard.protect(agent_id="support-bot")  # works for normal and async functions
def search_web(query):
    ...

# ... let your agent run, then:
print(guard.report().text())            # what it saw, and what it WOULD have blocked
```

When the report looks right, switch to blocking with one word:

```python
guard = LoopGuard(mode="enforce")       # a refused call raises LoopDetected before your function runs
```

Catch it where it suits you:

```python
from loop_guard import LoopDetected

try:
    search_web("AI news")
except LoopDetected as e:
    print(e)              # Loop detected (structural_loop): agent 'support-bot' called 'search_web' with the same arguments 6 times, with no results recorded (limit 5)
    print(e.loop_type)    # "structural_loop", stable and safe to branch on
    print(e.details)      # the numbers behind it
```

---

## What it catches

**Rules that can refuse a call** (they only refuse in `enforce` mode):

| Rule | Fires when | Default |
|---|---|---|
| `velocity_loop` | One agent makes too many calls in a short window. The agent is then **paused**, and released automatically. | more than 20 calls in 30s, pause 120s |
| `agent_paused` | A call arrives while the agent is paused. | n/a |
| `structural_loop` | The **same tool with the same arguments** is called again and again, and it is not getting new results. | more than 5 times within 1 hour. Not refused while the results keep changing (see below) |
| `step_cap` | A run uses more than `max_steps` calls. | off |
| `cost_cap` | A run has spent `max_cost_usd`. | off |

**Signals** (recorded and reported, they never refuse a call unless you say so):

| Signal | Meaning |
|---|---|
| `spike_score` | Call rate or output size is far above this agent's own normal. Includes a 24-hour spend projection. Can pause the agent if you set `score_action="pause"`. |
| `tool_hammering` | One tool called very often, with changing arguments. |
| `circular_calls` | A short cycle of tools repeating, like search, read, search, read, search, read. |
| `recursive_calls` | An agent nested deeper and deeper inside its own calls. |
| `agents_calling_each_other` | Agent A calls B, which calls A. |
| `name_only_repeats` | One tool called more than 10 times in an hour with no arguments given. Without arguments the guard warns but does not refuse (see below). |
| `repeats_with_new_results` | The same call went past the repeat limit, but its results keep changing (a job-status poll, say), so it was allowed. |
| `same_result` | One tool returned exactly the same result 5 times in a row: the agent keeps asking without getting anywhere. Empty results (`None`, `True`, `""`, `[]`) are ignored. Set `same_result_action="refuse"` to refuse the next call. |

`recursive_calls` and `agents_calling_each_other` need `parent_span_id` on events (see "Without the decorator" below).

**Same tool, different arguments is not a loop.** An agent reading 30 different files is
busy, not stuck. `@guard.protect` fingerprints each call's arguments and keeps only a
short hash, never the arguments themselves. Tool names are matched loosely, so
`search_web`, `searchWeb`, `search-web` and `search_web_v2` count as one tool.

**Polling for progress is allowed.** An agent polling a job with `job_status("job-7")`
sends the same arguments every time, but the answer changes: 10%, 20%, 30%. So the
same-arguments rule refuses a repeat only once its results stop changing: the last 5
identical, or no results recorded at all. A poll stuck on one answer is refused from the
call after its 5th identical result. `@guard.protect` records results for you; without it,
call `guard.record_result(...)` with the call's `args_hash`.

**When no arguments are given** (`args_hash=None`), the guard cannot tell six reads of
six files from one search run six times, so it can only count calls by tool name. On
public agent runs (below), refusing above 5 calls an hour by name stopped 819 of 1,153 runs
without a clear loop (71%), so by default the guard only warns: `name_only_repeats` above 10 calls an hour, and a
one-time log line the first time it sees such a call. The speed rule and the caps still
refuse. `LoopGuard(preset="strict")` refuses above 5, as 0.1.0 did, for teams that prefer
false alarms to missed loops. Passing arguments (or using `@guard.protect`) is the way to
get loops refused.

---

## Measured on public agent runs

The test replays 1,159 real agent runs (32,590 tool calls, mostly Claude Code) from the public
[Exgentic/agent-llm-traces](https://huggingface.co/datasets/Exgentic/agent-llm-traces)
dataset through this version, with default settings and the runs' own timestamps. The
data does not say which runs looped, so the test uses one strict label: a run is a clear
loop if one call (same tool, same arguments) got the same result 6 or more times in a row.
That marks 6 runs; the other 1,153 are runs without a clear loop.

| Rule, and how the runs were replayed | Runs without a clear loop it refuses | Clear loops caught |
|---|---|---|
| Same arguments (`structural_loop`) | 5 of 1,153. On inspection all 5 are loops the label missed: in four runs an agent called `finish` 6 times with the same arguments; in one, a speed test returned the same result 5 times in a row | 6 of 6 |
| Speed (`velocity_loop`, 20 calls in 30 s) | 63 of 1,153 (5.5%) | 0 of 6 |
| Count by tool name, default (same runs with arguments removed) | 0 beyond the speed rule | 0 of 6 |
| Count by tool name, `preset="strict"` (same runs with arguments removed) | 819 of 1,153 (71%) | 6 of 6 |

**Why the speed default stays at 20 calls in 30 s.** It matches SAVI's hosted loop
detection, so limits you tune here carry over. It is a backstop against runaway bursts,
not a loop detector, and in this data it caught none of the clear loops. Agents often
ask for many tool calls in one reply (up to 30 at once here), which is what trips it.
No run without a clear loop went above 60 calls in 30 s. If your agents fan out like
this, run in shadow mode first, and raise `velocity_call_limit` if the report shows the
speed rule firing on honest work.

Limits of this test: 6 labelled loops is a small set, the label only sees exact repeats
where results were recorded, and these are benchmark runs, not production traffic. The
method and scripts are in [evidence/README.md](evidence/README.md).

---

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

---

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

---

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

---

## Rules on what a tool may do

The same decorator can check a call's arguments before the call runs: a cap on a number,
the domains a URL may point at, and a threshold above which someone has to approve.

A line in the system prompt cannot stop a model that falls for a prompt injection. A rule
on the tool call can. In [examples/07_injected_refund.py](examples/07_injected_refund.py),
a customer ticket tells the model to refund INR 50,000 when the system prompt allows INR 5,000.
In shadow mode the refund goes through and the guard reports it; in enforce mode the call is
refused before it reaches the payments API. The recording below is that script running; it is
made from [demo/injected-refund.tape](demo/injected-refund.tape), and [demo/README.md](demo/README.md) shows how to record it again.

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
| `max` | the argument is above the limit, or is not a number the guard can read (text such as `"abc"`, `None`, NaN, infinity, `True`). Numbers sent as text, like `"120.50"`, are read. |
| `allowed_domains` | the URL's host is not one of the domains or a subdomain of one. The host is the one the request really goes to, so `https://api.stripe.com@evil.com` and `https://api.stripe.com.evil.com` are refused, and so is a URL with no scheme. A list of URLs passes only if every one does. |
| `approval_above` | the argument is above the threshold and your `approver` does not return `True`. It is asked only when the guard is enforcing and no other rule already refuses the call. With no approver, or an approver that fails, the call is refused. |

Rules follow the guard's `mode`: in shadow they are logged and counted in the report, and
the call runs. A rule can have its own `mode`, so a new rule can stay in shadow while the
guard already enforces loops. A refused call raises `RuleBroken`, which is a
`LoopDetected`, so an existing `except LoopDetected` still catches it.

The rules read argument values in memory. Logs, alerts and the audit file name the rule,
the argument and the limit, not the value, unless you pass `show_value=True` to a rule.
A rule that names an argument the tool does not have fails when the decorator is applied,
not silently at run time. `guard.update_rules([...], actor="you")` swaps the rules while
running and writes who did it to the audit file.

---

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

---

## Honest limits

- **It runs inside your process.** It protects calls that go through it. Code that does
  not use the decorator or `check_call()` is not covered, and it cannot stop a call already in flight.
- **State is per process.** Several workers each keep their own counts.
- **Without arguments, a loop is warned about, not refused**, unless you choose
  `preset="strict"`. Only the speed rule and the caps refuse. Pass `args_hash` (or use the
  decorator) to get loops refused.
- **The speed rule refuses honest parallel work at its default.** On public agent runs it
  would have refused 5.5% of the runs without a clear loop, because agents ask for many tool calls at once.
  Start in shadow mode and raise `velocity_call_limit` if that matches your agents.
- **A loop whose results keep changing is not refused** by the same-arguments rule, for
  example a tool that puts the time in every reply. The speed rule and the caps still apply.
- **`same_result` only signals by default**, because many honest tools always return the
  same reply (`{"ok": true}`). Hashing a result takes time in proportion to its size;
  `same_result_limit=None` switches hashing off.
- **Shadow mode is the default, so nothing is blocked until you choose `enforce`.**
  The logs and alerts say "SHADOW" loudly so nobody mistakes it for protection.
- **Rephrased retries slip past the same-arguments rule**, because the arguments differ.
  `tool_hammering` and `spike_score` signal on those, but they do not refuse calls.
- **Tool rules see only the calls that go through the guard**, with their arguments: the
  decorator, or `check_call(event, arguments=...)`. They check one argument against a fixed
  limit; they do not add up amounts across calls, so ten refunds of 400 each pass a cap of 500.
- **A rule check that fails inside the guard follows `fail_open`**, like every other check: with
  the default `fail_open=True` the call is allowed and the error is logged. An approver that fails
  is different: the call is refused.
- **Audit signatures show a line was edited. They do not stop someone with the secret
  from writing new lines.**
- **"Avoidable" spend is an estimate.** It adds up the cost of calls the guard would have refused,
  assuming those calls were wasted. Treat it as a pointer to where to look, not an invoice.
- **`replay` loads the whole file into memory** so it can sort by time, and takes cost only from the
  `cost_usd` you put in the trace.
- It decides from timestamps on events, so it is deterministic and easy to test: replay a
  recorded trace and you get the same answer.

---

## Going further

This package is the single-process piece. Running it across many agents and teams,
with central limits, a shared dashboard and org-wide enforcement is what the hosted
[SAVI loop detection](https://www.datagras.com/savi/platform/loop-detection) does. Its
three headline limits (call limit, window, pause length) use the same defaults and
allowed ranges as this package, so what you tune here carries over.

---

## Contributing and license

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md). MIT licensed:
see [LICENSE](LICENSE).
