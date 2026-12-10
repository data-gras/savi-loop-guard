"""
04 - Stop a run when it has spent its budget.

    python examples/04_cost_cap.py

Tell the guard what each call cost (here via `cost_of`) and give the run a ceiling. The next
call after the budget is spent is refused, even though no single call looked like a loop.
Use `max_steps` the same way to cap the number of calls.
"""
from loop_guard import LoopDetected, LoopGuard

guard = LoopGuard(mode="enforce", max_cost_usd=0.05)


# `cost_of` receives the function's return value and returns its cost in US dollars.
@guard.protect(agent_id="researcher", cost_of=lambda reply: reply["cost_usd"])
def call_llm(prompt):
    return {"text": f"answer to {prompt!r}", "cost_usd": 0.02}      # a real call would report real usage


for step in range(1, 10):
    try:
        call_llm(f"question number {step}")                      # different every time: not a loop
        print(f"step {step}: ran")
    except LoopDetected as stop:
        print(f"step {step}: refused: {stop}")
        break

print()
print(guard.report().text())
