"""
01 - Catch a stuck agent without blocking anything.

    python examples/01_quickstart.py

The guard starts in SHADOW mode: it watches, logs what it WOULD have refused, and lets every
call through. That makes it safe to try on real traffic first.
"""
from loop_guard import LoopGuard

guard = LoopGuard(mode="shadow")


# One line wraps any tool. The function's own name is the tool name, and its arguments are
# fingerprinted (only a short hash is kept) so the guard can tell "same call again" from
# "same tool, new question".
@guard.protect(agent_id="support-bot")
def search_web(query):
    return f"results for {query!r}"          # a real agent would call a search API here


# A stuck agent: the same failing search, over and over.
for attempt in range(8):
    search_web("refund policy order 88123")

# A busy but healthy agent: the same tool, a different question each time. This is not a loop.
for topic in ["shipping times", "returns", "warranty", "invoices", "tax", "gift cards", "stock", "sizing"]:
    search_web(topic)

print()
print(guard.report().text())
