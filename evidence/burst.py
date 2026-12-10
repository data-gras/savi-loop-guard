import sys, json, collections
from datetime import datetime
raw = [json.loads(l) for l in open(sys.argv[1], encoding="utf-8")]
labels = json.load(open(sys.argv[2]))
runs = collections.defaultdict(list)
for r in raw: runs[r["agent_id"]].append(r)
T = lambda s: datetime.fromisoformat(s).timestamp()
def max_in(ts, w):
    ts = sorted(ts); best = j = 0
    for i, t in enumerate(ts):
        while ts[j] < t - w: j += 1
        best = max(best, i - j + 1)
    return best
calls30 = []; turns30 = []; batch = []
for a, c in runs.items():
    ts = [T(r["timestamp"]) for r in c]
    calls30.append(max_in(ts, 30)); turns30.append(max_in(sorted(set(ts)), 30))
    batch.append(max(collections.Counter(ts).values()))
def pct(v, p): v = sorted(v); return v[min(len(v)-1, int(p/100*len(v)))]
for name, v in (("max calls in any 30s", calls30), ("max model turns in any 30s", turns30), ("largest single parallel batch", batch)):
    print(f"{name:32} median {pct(v,50):3}  p90 {pct(v,90):3}  p99 {pct(v,99):3}  max {max(v):3}")
for lim in (20, 30, 50, 100):
    print(f"  runs over {lim:3} calls/30s: {sum(x > lim for x in calls30)}")

# the 5 honest runs the progress-aware rule still refuses
def rule(c):
    per = collections.defaultdict(list); streak = {}
    for r in sorted(c, key=lambda r: r["timestamp"]):
        k = (r["tool"], r["args_hash"]); t = T(r["timestamp"]); per[k].append(t)
        n = sum(1 for x in per[k] if t - 3600 <= x <= t); s = streak.get(k)
        if n > 5 and (s is None or s[1] >= 5): return r["tool"], n, s
        if "result_hash" in r:
            streak[k] = [r["result_hash"], s[1] + 1] if s and s[0] == r["result_hash"] else [r["result_hash"], 1]
    return None
print()
for a, c in runs.items():
    hit = rule(c)
    if hit and a not in labels:
        k = (hit[0]); same = [r for r in c if r["tool"] == hit[0]]
        res = [r.get("result_hash", "-")[:4] for r in sorted(same, key=lambda r: r["timestamp"])]
        print(f"  honest? {c[0]['harness']:12} {hit[0][:34]:34} streak {hit[2]}  results in order: {' '.join(res[:16])}")
