"""Compare candidate rules against one objective label on the public runs.
Label 'clear loop': some call (same tool, same arguments) got the same result 6 or more times in a row
for that tool+arguments within an hour. Identical input and identical output again and again cannot be progress."""
import sys, json, collections
from datetime import datetime
raw = [json.loads(l) for l in open(sys.argv[1], encoding="utf-8")]
runs = collections.defaultdict(list)
for r in raw: runs[r["agent_id"]].append(r)
T = lambda s: datetime.fromisoformat(s).timestamp()
for a in runs:
    runs[a].sort(key=lambda r: r["timestamp"])
    for r in runs[a]: r["t"] = T(r["timestamp"])

def window_count(times, t, w):
    return sum(1 for x in times if t - w <= x <= t)

def clear_loop(calls):
    streak = {}
    for r in calls:
        if "result_hash" not in r: continue
        k = (r["tool"], r["args_hash"]); s = streak.get(k)
        streak[k] = [r["result_hash"], s[1] + 1] if s and s[0] == r["result_hash"] else [r["result_hash"], 1]
        if streak[k][1] >= 6: return True
    return False

def rules(calls):
    hit = set()
    times, turns = [], []
    per_key = collections.defaultdict(list); per_tool = collections.defaultdict(list)
    res_streak_key = {}; res_streak_tool = {}
    for r in calls:
        t = r["t"]; times.append(t)
        if not turns or turns[-1] != t: turns.append(t)
        if window_count(times, t, 30) > 20: hit.add("speed: >20 calls/30s")
        if window_count(turns, t, 30) > 20: hit.add("speed: >20 model turns/30s")
        k = (r["tool"], r["args_hash"])
        per_key[k].append(t); per_tool[r["tool"]].append(t)
        same_args = window_count(per_key[k], t, 3600)
        if same_args > 5: hit.add("same args >5/h")
        # progress-aware: refuse same args only while the results are not changing
        s = res_streak_key.get(k)
        if same_args > 5 and (s is None or s[1] >= 5): hit.add("same args >5/h, results not changing")
        if window_count(per_tool[r["tool"]], t, 3600) > 20: hit.add("no args: >20/h by name")
        st = res_streak_tool.get(r["tool"])
        if st and st[1] >= 5: hit.add("no args: same result 5x in a row")
        if "result_hash" in r:
            res_streak_key[k] = [r["result_hash"], s[1] + 1] if s and s[0] == r["result_hash"] else [r["result_hash"], 1]
            res_streak_tool[r["tool"]] = [r["result_hash"], st[1] + 1] if st and st[0] == r["result_hash"] else [r["result_hash"], 1]
    return hit

label = {a: clear_loop(c) for a, c in runs.items()}
loops = sum(label.values()); n = len(runs)
print(f"{n} runs, {loops} clear loops by the label, {n - loops} without one\n")
flag = collections.defaultdict(set)
for a, c in runs.items():
    for h in rules(c): flag[h].add(a)
print(f"{'rule':42} {'runs refused':>12} {'loops caught':>13} {'honest runs refused':>20}")
for h in sorted(flag):
    caught = sum(label[a] for a in flag[h]); honest = len(flag[h]) - caught
    print(f"{h:42} {len(flag[h]):>12} {caught:>6} of {loops:<4} {honest:>8} ({100*honest/(n-loops):.1f}%)")
json.dump({a: True for a, v in label.items() if v}, open(sys.argv[2], "w"))
