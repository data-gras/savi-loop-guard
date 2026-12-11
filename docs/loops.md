# What loop detection catches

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

`recursive_calls` and `agents_calling_each_other` need `parent_span_id` on events (see [Without the decorator](reference.md#without-the-decorator)).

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
[public agent runs](measured.md), refusing above 5 calls an hour by name stopped 819 of 1,153 runs
without a clear loop (71%), so by default the guard only warns: `name_only_repeats` above 10 calls an hour, and a
one-time log line the first time it sees such a call. The speed rule and the caps still
refuse. `LoopGuard(preset="strict")` refuses above 5, as 0.1.0 did, for teams that prefer
false alarms to missed loops. Passing arguments (or using `@guard.protect`) is the way to
get loops refused.
