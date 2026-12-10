"""Replay the converted public runs through loop-guard and count which runs it would refuse a call in.
Usage: analyze.py <package dir> calls.jsonl details.json [labels.json]"""
import sys, json, logging, collections
sys.path.insert(0, sys.argv[1])
from loop_guard import LoopGuard
from loop_guard.replay import parse_line
logging.getLogger("loop_guard").setLevel(logging.ERROR)

raw = [json.loads(l) for l in open(sys.argv[2], encoding="utf-8")]
harness = {r["agent_id"]: r["harness"] for r in raw}
bench = {r["agent_id"]: r["benchmark"] for r in raw}
calls_per_run = collections.Counter(r["agent_id"] for r in raw)
details = {}
loops = set(json.load(open(sys.argv[4]))) if len(sys.argv) > 4 else set()

def replay(strip_args, preset):
    guard = LoopGuard(preset=preset)
    parsed = []
    for n, r in enumerate(raw, 1):
        r = dict(r)
        if strip_args:
            r.pop("args_hash", None)
        parsed.append(parse_line(json.dumps(r), n))
    parsed.sort(key=lambda p: p[0].timestamp)
    seen = collections.Counter()
    trips = collections.defaultdict(list)
    for event, _, _, result_hash in parsed:
        seen[event.agent_id] += 1
        d = guard.check_call(event)
        if result_hash:
            guard.record_result(event.agent_id, event.tool_call, result_hash=result_hash, args_hash=event.args_hash)
        for t in d.trips:
            trips[event.agent_id].append((seen[event.agent_id], t.kind.value, t.refuses_call, t.summary))
    return trips

runs = len(calls_per_run)
print(f"{runs} runs, {len(raw)} tool calls; by framework:", dict(collections.Counter(harness.values())))
for strip_args in (False, True):
    for preset in ("balanced", "strict"):
        trips = replay(strip_args, preset)
        refused_runs = {a for a, ts in trips.items() if any(r for _, _, r, _ in ts)}
        by_rule = collections.Counter(k for a in refused_runs for k in {k for _, k, r, _ in trips[a] if r})
        signal_runs = collections.Counter(k for a, ts in trips.items() for k in {k for _, k, r, _ in ts if not r})
        label = f"{'no args' if strip_args else 'with args'} / {preset}"
        print(f"\n[{label}] runs with a would-refuse: {len(refused_runs)} of {runs} ({100*len(refused_runs)/runs:.1f}%)")
        if loops:
            honest = refused_runs - loops
            print(f"   honest runs refused: {len(honest)} of {runs - len(loops)}; "
                  f"clear loops caught: {len(refused_runs & loops)} of {len(loops)}")
        print("   by refusing rule (runs):", dict(by_rule))
        print("   runs with signals:", dict(signal_runs))
        print("   by framework:", dict(collections.Counter(harness[a] for a in refused_runs)))
        details[label] = {a: {"harness": harness[a], "benchmark": bench[a], "calls": calls_per_run[a], "trips": trips[a][:40]}
                          for a in refused_runs}
json.dump(details, open(sys.argv[3], "w"), indent=1)
