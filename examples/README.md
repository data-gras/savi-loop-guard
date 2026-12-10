# Examples

Every example runs offline with no API keys, from the repository root, after
`pip install -e .` (or `pip install savi-loop-guard`):

| File | What it shows | Run it |
|---|---|---|
| [`01_quickstart.py`](01_quickstart.py) | Shadow mode: a stuck agent is reported, a busy healthy one is not, and nothing is blocked | `python examples/01_quickstart.py` |
| [`02_shadow_to_enforce.py`](02_shadow_to_enforce.py) | Watch first, then switch the same guard to blocking | `python examples/02_shadow_to_enforce.py` |
| [`03_async_agent.py`](03_async_agent.py) | The decorator on an `async def` tool | `python examples/03_async_agent.py` |
| [`04_cost_cap.py`](04_cost_cap.py) | Stop a run when it has spent its budget | `python examples/04_cost_cap.py` |
| [`05_alerts_to_webhook.py`](05_alerts_to_webhook.py) | A signed webhook alert, received and verified locally | `python examples/05_alerts_to_webhook.py` |
| [`06_tool_rules.py`](06_tool_rules.py) | A refund cap, approval above a threshold and allowed domains, in shadow and then enforced | `python examples/06_tool_rules.py` |
| [`07_injected_refund.py`](07_injected_refund.py) | A prompt injection asks for an INR 50,000 refund the system prompt forbids; the guard refuses the tool call before it reaches the payments API | `python examples/07_injected_refund.py` |

## Try it on your own traffic

[`sample_trace.jsonl`](../loop_guard/sample_trace.jsonl) ships inside the package: a synthetic recording of
three agents (one healthy, one stuck, one runaway). Replay it, then replay a file of your own the same way:

```bash
savi-loop-guard replay --sample
savi-loop-guard replay your_trace.jsonl
```

One JSON object per line. Only the first three fields are required:

```json
{"agent_id": "support-bot", "tool": "search_web", "timestamp": "2026-03-02T09:12:05Z", "args": {"query": "refund policy"}, "cost_usd": 0.006}
```

| Field | Meaning |
|---|---|
| `agent_id` | Who made the call (alias `agent`) |
| `tool` | The tool called (aliases `tool_call`, `tool_name`) |
| `timestamp` | ISO 8601 text, or epoch seconds or milliseconds (aliases `time`, `ts`) |
| `args` | The call's arguments, any JSON. Fingerprinted locally; never printed or stored |
| `args_hash` | Use instead of `args` if you hash arguments yourself |
| `cost_usd`, `tokens_out` | Optional: lets the report show spend and avoidable spend |
| `span_id`, `parent_span_id` | Optional: enables the nesting and ping-pong signals |

Useful options: `--json` for machine-readable output, `--fail-on-flags` to exit with status 1 in CI
if any call would have been refused, `--mode enforce`, and `--call-limit`, `--window`, `--pause`,
`--repeat-limit` to try other settings. Lines that cannot be read are skipped and listed by line
number, so a messy log still gives you a report.
