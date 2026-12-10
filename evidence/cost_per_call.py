"""Cost of one tool call in Exgentic/agent-llm-traces, from the token counts each model turn records.

Usage: python cost_per_call.py [local parquet glob]   (default: stream all 39 files from Hugging Face)
Same run filter as convert.py. A turn's cost is split evenly over the tool calls it asked for.
"""
import sys, json, statistics, collections
import duckdb

PRICE = {"aws/claude-opus-4-5": (5.0, 0.50, 25.0)}  # $ per million: input, cache hit, output (Opus 4.5 list price)

if len(sys.argv) > 1:
    files = [sys.argv[1]]
else:
    duckdb.sql("LOAD httpfs")
    files = [f"https://huggingface.co/datasets/Exgentic/agent-llm-traces/resolve/main/data/train-{i:05d}-of-00039.parquet"
             for i in range(39)]

turns = collections.defaultdict(list)  # (harness, model) -> [(input tokens, output tokens, tool calls)]
for f in files:
    q = f"SELECT harness, models, spans FROM read_parquet('{f}') WHERE harness <> 'smolagents_code'"
    for harness, models, spans in duckdb.sql(q).fetchall():
        for s in spans:
            a = s["attributes"]
            n = sum(1 for m in json.loads(a.get("gen_ai.output.messages") or "[]")
                    for p in m.get("parts", []) if p.get("type") == "tool_call")
            if n and a.get("gen_ai.usage.input_tokens") is not None:
                model = a.get("gen_ai.response.model") or (models or [""])[0]
                turns[(harness, model)].append((int(a["gen_ai.usage.input_tokens"]),
                                                int(a.get("gen_ai.usage.output_tokens") or 0), n))

for (harness, model), v in sorted(turns.items(), key=lambda kv: -len(kv[1])):
    print(f"{harness:32} {model:48} turns={len(v):6} input_median={statistics.median(r[0] for r in v):8.0f} "
          f"output_median={statistics.median(r[1] for r in v):5.0f} calls_per_turn={sum(r[2] for r in v) / len(v):.2f}")

v = turns[("claude_code", "aws/claude-opus-4-5")]
inp, hit, out = PRICE["aws/claude-opus-4-5"]
listed = [(i * inp + o * out) / 1e6 / n for i, o, n in v]
cached = [(i * hit + o * out) / 1e6 / n for i, o, n in v]
print(f"\nclaude_code on Claude Opus 4.5, {len(v)} turns: median cost per tool call "
      f"${statistics.median(listed):.3f} at list input price, ${statistics.median(cached):.3f} if all input were cache hits")
