"""Exgentic/agent-llm-traces -> loop-guard replay lines (one per tool call). Args and results kept only as hashes."""
import sys, json, duckdb
sys.path.insert(0, sys.argv[1])
from loop_guard import fingerprint_args
from loop_guard.detector import _is_empty_result
out = open(sys.argv[2], "w", encoding="utf-8")
duckdb.sql("LOAD httpfs")
runs = calls = 0
for i in range(39):
    url = f"https://huggingface.co/datasets/Exgentic/agent-llm-traces/resolve/main/data/train-{i:05d}-of-00039.parquet"
    q = f"SELECT session_id, harness, benchmark, models, spans FROM read_parquet('{url}') WHERE harness <> 'smolagents_code'"
    for sid, harness, bench, models, spans in duckdb.sql(q).fetchall():
        spans = sorted(spans, key=lambda s: s["start_time"])
        results = {}
        for s in spans:
            for m in json.loads(s["attributes"]["gen_ai.input.messages"] or "[]"):
                for p in m.get("parts", []):
                    if p.get("type") == "tool_call_response" and p.get("id"):
                        results[p["id"]] = p.get("result")
        n = 0
        for s in spans:
            for m in json.loads(s["attributes"]["gen_ai.output.messages"] or "[]"):
                for p in m.get("parts", []):
                    if p.get("type") != "tool_call":
                        continue
                    line = {"agent_id": sid, "tool": p.get("name"), "timestamp": s["end_time"],
                            "args_hash": fingerprint_args(p.get("arguments")),
                            "harness": harness, "benchmark": bench, "model": (models or [""])[0]}
                    if p.get("id") in results and not _is_empty_result(results[p["id"]]):
                        line["result_hash"] = fingerprint_args(results[p["id"]])
                    out.write(json.dumps(line) + "\n"); n += 1
        if n:
            runs += 1; calls += n
    print(i, runs, calls, flush=True)
out.close()
