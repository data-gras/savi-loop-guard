# Measured on public agent runs

The test replays 1,159 real agent runs (32,590 tool calls, mostly Claude Code) from the public
[Exgentic/agent-llm-traces](https://huggingface.co/datasets/Exgentic/agent-llm-traces)
dataset through savi-loop-guard 0.3.0, with default settings and the runs' own timestamps. The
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
method and scripts are in [evidence/README.md](../evidence/README.md).

## How to read the 6 of 6

The label and the same-arguments rule look for nearly the same thing: one call repeated with
the same result. So catching all 6 is expected and proves little. The more useful figure is how
many runs without a clear loop each rule refuses.

## The dollar figures in the demo

The dollar figures in the demo are a projection, and the demo says so. Each call is priced
at $0.148, the median cost of one tool call in public Claude Code runs on Claude Opus 4.5
at Anthropic's list price, or $0.019 if every input token were cached. At that price the 8
calls the guard would refuse cost $1.18, and a loop like the stuck searcher's, one call
every 4 seconds, costs about $133 an hour ($17 cached). The method is in
[evidence/README.md](../evidence/README.md#cost-per-tool-call).
