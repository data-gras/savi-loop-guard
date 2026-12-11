# savi-loop-guard

[![tests](https://github.com/data-gras/savi-loop-guard/actions/workflows/test.yml/badge.svg)](https://github.com/data-gras/savi-loop-guard/actions/workflows/test.yml)

**Stop an AI agent that is stuck in a loop before it burns your budget, and refuse tool calls that break your rules.**

A Python library that checks each tool call before it runs. It has no dependencies and needs no
account or API key. Nothing is sent over the network unless you switch on an alert.

It starts in *shadow mode*: it tells you what it would refuse, and refuses nothing until you say so.

## Tested on 1,159 public agent runs

We replayed 32,590 recorded tool calls through the loop checks in version 0.3.0, at their default settings.
This is how often they would have refused a run that didn't look stuck:

| Rule | Refused, out of 1,153 runs without a clear loop |
|---|---|
| Same call repeated | 5. We checked all five, and each was a loop |
| Too many calls at once (20 in 30 seconds) | 63 (5.5%). It trips when an agent asks for many calls in one reply, so raise the limit if yours do |

The other 6 runs had a clear loop, and the repeat rule caught all 6. That is a small set, and these
are benchmark runs, not production. [Method, full results and limits](https://github.com/data-gras/savi-loop-guard/blob/main/docs/measured.md).

## Try it

```bash
pip install savi-loop-guard
savi-loop-guard demo
```

The demo simulates three agents, with no keys and no waiting. To run it in a browser instead,
[open a Codespace](https://codespaces.new/data-gras/savi-loop-guard) and type `savi-loop-guard demo`.

```
STEP 1 - SHADOW mode (the default): the guard watches and reports, nothing is blocked
  healthy-reader    8 calls   would block: 0   (no false alarms)
  stuck-searcher    8 calls   would block: 3   first at call 6: agent 'stuck-searcher' called 'search_web' with the same arguments 6 times, the last 5 with the same result (limit 5)
  runaway-burst    26 calls   would block: 5   first at call 21: agent 'runaway-burst' made 21 calls in 8s (limit 20 per 30s); paused for 120s
```

**Then try it on your own logs,** without changing your agent:

```bash
savi-loop-guard replay --sample             # a small trace that ships with the package
savi-loop-guard replay your_trace.jsonl     # your own
```

This shows what the guard would have refused, without printing the arguments. Your file needs one JSON object per line, with `agent_id`,
`tool` and `timestamp`. [File format and seven runnable examples](https://github.com/data-gras/savi-loop-guard/blob/main/examples/README.md).

## Use it in your agent

```python
from loop_guard import LoopGuard, Rule

guard = LoopGuard(mode="shadow", rules=[     # shadow = report only, "enforce" = refuse
    Rule.max("refund", "amount", 500),
])

@guard.protect(agent_id="support-bot")       # works for normal and async functions
def refund(order_id, amount):
    ...

# ... let your agent run, then:
print(guard.report().text())
```

In `enforce` mode a refused call raises `LoopDetected` before your function runs.

![A terminal runs examples/07_injected_refund.py. The guard is set up with one rule, Rule.max("refund", "amount", 5000). In shadow mode both refunds run, INR 1,200 and INR 50,000, and the guard reports it would have refused 1 of 2 calls. In enforce mode the INR 50,000 refund is refused (over_max) and only the INR 1,200 refund reaches the payments API.](https://raw.githubusercontent.com/data-gras/savi-loop-guard/main/docs/images/demo-injected-refund.gif)

In this recording a customer ticket asks for ten times the refund limit. A stand-in
function plays the model that falls for it, so you can run
[the script](https://github.com/data-gras/savi-loop-guard/blob/main/examples/07_injected_refund.py) without an API key.

## What it checks

- **Repeated calls:** the same tool with the same arguments, more than 5 times in an hour. Polling is
  allowed while the answer keeps changing.
- **Speed:** more than 20 calls in 30 seconds pauses that agent for 2 minutes.
- **Step and cost caps:** stop a run at a number of calls or an amount of money. Off until you set them;
  a money cap also needs you to pass in what each call cost.
- **Tool rules:** a limit on a number, a list of allowed web domains, or approval from a person.
- **Warning signs:** spikes, circular calls and similar patterns are reported. By default they refuse nothing.

![How savi-loop-guard works: an agent's tool call passes through the guard, which checks a speed limit (calls per time window), repeated calls with the same tool and arguments, step and cost caps, behaviour signals (spikes, hammering, circular calls) and tool rules (limits per tool, or hold for approval). If no rule is broken the call runs. If one is, enforce mode refuses it before it runs, or asks a person to approve; shadow mode, the default, only logs it. Reports show calls, refusals, spend and avoidable spend; an optional signed audit log records flags and changes; alerts go to Slack, PagerDuty, a webhook or email.](https://raw.githubusercontent.com/data-gras/savi-loop-guard/main/docs/images/loop-guard-overview.png)

## Where this fits

They work together. If your agent can spend money or change data, use more than one.

| Approach | Good for | What it misses |
|---|---|---|
| Instruction in the system prompt | Steering the model with no extra code | It is a request. A prompt injection can talk the model out of it |
| Sandbox and permissions | Containing what code can reach | A permitted action used badly, such as a refund that is too large or a call repeated all night |
| Gateway in front of the model | Keys, budgets and limits across teams | Tool calls that run inside your app and never pass through it |
| **savi-loop-guard** | Checking each tool call and its arguments, inside your app, before it runs | Calls that do not go through it, and totals across several processes |

## When not to use this

- **You run code you don't trust.** Use a sandbox. This runs inside your process and cannot contain it.
- **You need one limit across many workers.** Each process keeps its own counts.
- **You need a limit on a total amount,** such as refunds per day. Tool rules check one call at a time:
  ten refunds of 400 pass a cap of 500.
- **You can't wrap the tools,** because they run on someone else's service or aren't in Python 3.11 or later.
- **You want to filter the model's text.** This only checks tool calls.

See the full [list of limits](https://github.com/data-gras/savi-loop-guard/blob/main/docs/limits.md).

## More

| Page | What is in it |
|---|---|
| [What loop detection catches](https://github.com/data-gras/savi-loop-guard/blob/main/docs/loops.md) | Every rule and signal, with its default |
| [Tool rules](https://github.com/data-gras/savi-loop-guard/blob/main/docs/tool-rules.md) | Limits, allowed domains, approvals, rules in a JSON file |
| [Reference](https://github.com/data-gras/savi-loop-guard/blob/main/docs/reference.md) | Settings, cost caps, alerts, audit trail, use without the decorator |
| [Test results](https://github.com/data-gras/savi-loop-guard/blob/main/docs/measured.md) | The public runs, the method and what it does not show |
| [Limits](https://github.com/data-gras/savi-loop-guard/blob/main/docs/limits.md) | What the guard does not do |
| [Changelog](https://github.com/data-gras/savi-loop-guard/blob/main/CHANGELOG.md) | What changed in each version |

This package covers one process. For central limits and a shared dashboard across teams, see the hosted
[SAVI loop detection](https://www.datagras.com/savi/platform/loop-detection).

## Contributing and license

See [CONTRIBUTING](https://github.com/data-gras/savi-loop-guard/blob/main/CONTRIBUTING.md) and
[SECURITY](https://github.com/data-gras/savi-loop-guard/blob/main/SECURITY.md).
MIT: see [LICENSE](https://github.com/data-gras/savi-loop-guard/blob/main/LICENSE).
