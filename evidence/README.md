# False-positive evidence for savi-loop-guard

Data: [Exgentic/agent-llm-traces](https://huggingface.co/datasets/Exgentic/agent-llm-traces) (licence CDLA-Permissive-2.0), OpenTelemetry traces of real agent runs with wall-clock timestamps. Used: the 1,159 runs whose traces record tool calls as separate parts (Claude Code, tool_calling, tool_calling_with_shortlisting, openai_solo), 32,590 tool calls. Not used: smolagents_code runs (tool calls are inside generated code).

Run on 10 Dec 2026, Windows ARM64, Python 3.12, duckdb 2.0.1:

1. `convert.py <package dir> calls.jsonl` streams all 39 Parquet files and writes one replay line per tool call. The timestamp is the end of the model response that asked for the call. Arguments and results are kept only as `fingerprint_args` hashes. Sub-agents in a Claude Code run share the run's id, so they count as one agent, which can only add flags.
2. `analyze.py <package dir> calls.jsonl details.json labels.json` replays every run through the package itself, with arguments and with them removed, under both presets, and scores the refusals against the label from step 3.
3. `compare.py calls.jsonl labels.json` scores candidate rules against one label: a run is a clear loop if one call (same tool, same arguments) got the same result 6 or more times in a row.
4. `burst.py calls.jsonl labels.json` measures how bursty honest runs are and lists the honest runs a rule still refuses.

Limits of the label: it only sees loops that repeat exactly, and only where results were recorded, so it finds 6 clear loops. The false-positive side is the strong number: 1,153 runs without a clear loop.

## Results with the released rules (re-run 10 Dec 2026)

Run on 0.2.0 on 10 Dec 2026, and again on 0.3.0 on 11 Dec 2026 from the same converted calls: the same runs were refused, by the same rules.

`analyze.py` on the package after the redesign (same-arguments rule refuses only while results are not changing; no count-based refusal without arguments; speed default 20 calls in 30 s):

| Replay | Honest runs refused (of 1,153) | Clear loops caught (of 6) | Refusing rules |
|---|---|---|---|
| With arguments, balanced or strict | 67 | 6 | velocity 63 runs, structural 11 runs |
| No arguments, balanced | 63 | 0 | velocity only |
| No arguments, strict | 819 | 6 | structural 825 runs |

The 5 honest-labelled runs the structural rule refuses were inspected: four `openai_solo` appworld runs call `finish` 6 times with the same arguments and no recorded result, and one tau2 telecom run gets the same `run_speed_test` result 5 times in a row. All 5 are loops the label misses because it needs 6 identical results. The velocity refusals come from parallel tool calls in one model reply (largest batch in an honest run: 30; most calls in any 30 s: 60).

Before the redesign (package as first built, same data): structural refused 20 runs with arguments, and without arguments the balanced preset refused 446 runs (even-beat rule 167, count above 20 an hour 370).

## Cost per tool call

The demo's price per call comes from the same dataset. Each model turn in the traces records `gen_ai.usage.input_tokens` and `gen_ai.usage.output_tokens`. `cost_per_call.py` takes every turn that asked for at least one tool call, prices it, and splits the cost evenly over the calls in that turn.

Basis: the 8,636 such turns in Claude Code runs on Claude Opus 4.5 (the largest group, and a Claude model with a published price). Median per turn: 28,948 input tokens, 109 output tokens, 1.19 tool calls. Price: Claude Opus 4.5 at $5 per million input tokens, $0.50 per million cache hits and $25 per million output tokens, from https://platform.claude.com/docs/en/about-claude/pricing, checked 10 Dec 2026.

| Input priced as | Median cost per tool call | Middle half of turns |
|---|---|---|
| List input price | $0.148 | $0.127 to $0.212 |
| All input as cache hits | $0.019 | $0.015 to $0.027 |

The traces do not record cache reads or writes, so the real cost usually sits between the two rows. Writing to the cache costs more than list input ($6.25 per million tokens for Claude Opus 4.5 with 5-minute caching, from the same page), so a run that writes a lot of cache can come out slightly above the first row. The demo prints both. Its hourly figure is arithmetic on the demo's own pace (one call every 4 seconds, 900 calls an hour), not a measurement, and a real loop's cost per call grows as its context grows.
