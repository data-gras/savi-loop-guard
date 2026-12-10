"""
02 - Move from "watch" to "block" with one word.

    python examples/02_shadow_to_enforce.py

Run in shadow first, read the report, and only then switch on enforcement. The switch is
recorded (who changed it, and when) if you give the guard an audit file.
"""
from loop_guard import LoopDetected, LoopGuard

guard = LoopGuard(mode="shadow")
calls_that_ran = []


@guard.protect(agent_id="support-bot")
def search_web(query):
    calls_that_ran.append(query)
    return f"results for {query!r}"


def stuck_agent():
    """Repeat the same search until the guard stops us, or give up after 10 tries."""
    for attempt in range(1, 11):
        try:
            search_web("refund policy order 88123")
        except LoopDetected as stop:
            print(f"  refused on attempt {attempt}: {stop}")
            return
    print("  all 10 attempts ran")


print("Shadow mode: nothing is refused")
stuck_agent()
print(f"  the tool really ran {len(calls_that_ran)} times")
print(f"  the guard says it would have refused {guard.report().agents['support-bot'].would_refuse} of them")

# Start a fresh run, then switch the same guard to enforcing.
guard.reset("support-bot")
calls_that_ran.clear()
guard.set_mode("enforce", actor="you")

print("\nEnforce mode: the sixth identical call never runs")
stuck_agent()
print(f"  the tool really ran {len(calls_that_ran)} times")
