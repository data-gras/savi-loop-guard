"""
03 - The same guard around an async tool.

    python examples/03_async_agent.py

@guard.protect works on `async def` functions exactly as it does on normal ones. The check
happens before the coroutine starts, so a refused call never touches the network.
"""
import asyncio

from loop_guard import LoopDetected, LoopGuard

guard = LoopGuard(mode="enforce")


@guard.protect(agent_id="crawler")
async def fetch_page(url):
    await asyncio.sleep(0)                   # stands in for a real HTTP request
    return f"<html>{url}</html>"


async def main():
    # Different pages: fine. (Keep the total under 20 calls in 30 seconds, the default call-rate limit,
    # or the guard would rightly pause this fast-running example before it reaches the loop.)
    for page in range(10):
        await fetch_page(f"https://example.com/page/{page}")
    print("10 different pages fetched without a problem")

    # The same page again and again: a loop.
    for attempt in range(1, 11):
        try:
            await fetch_page("https://example.com/flaky")
        except LoopDetected as stop:
            print(f"refused on attempt {attempt}: {stop}")
            return


asyncio.run(main())
