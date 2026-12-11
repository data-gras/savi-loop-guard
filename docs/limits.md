# Limits

- **It runs inside your process.** It protects calls that go through it. Code that does
  not use the decorator or `check_call()` is not covered, and it cannot stop a call already in flight.
- **State is per process.** Several workers each keep their own counts.
- **Without arguments, a loop is warned about, not refused**, unless you choose
  `preset="strict"`. Only the speed rule and the caps refuse. Pass `args_hash` (or use the
  decorator) to get loops refused.
- **The speed rule refuses honest parallel work at its default.** On public agent runs it
  would have refused 5.5% of the runs without a clear loop, because agents ask for many tool calls at once.
  Start in shadow mode and raise `velocity_call_limit` if that matches your agents.
- **A loop whose results keep changing is not refused** by the same-arguments rule, for
  example a tool that puts the time in every reply. The speed rule and the caps still apply.
- **`same_result` only signals by default**, because many honest tools always return the
  same reply (`{"ok": true}`). Hashing a result takes time in proportion to its size;
  `same_result_limit=None` switches hashing off.
- **Shadow mode is the default, so nothing is blocked until you choose `enforce`.**
  The logs and alerts say "SHADOW" loudly so nobody mistakes it for protection.
- **Rephrased retries slip past the same-arguments rule**, because the arguments differ.
  `tool_hammering` and `spike_score` signal on those, but they do not refuse calls.
- **Tool rules see only the calls that go through the guard**, with their arguments: the
  decorator, or `check_call(event, arguments=...)`. They check one argument against a fixed
  limit; they do not add up amounts across calls, so ten refunds of 400 each pass a cap of 500.
- **A rule check that fails inside the guard follows `fail_open`**, like every other check: with
  the default `fail_open=True` the call is allowed and the error is logged. An approver that fails
  is different: the call is refused.
- **Audit signatures show a line was edited. They do not stop someone with the secret
  from writing new lines.**
- **"Avoidable" spend is an estimate.** It adds up the cost of calls the guard would have refused,
  assuming those calls were wasted. Treat it as a pointer to where to look, not an invoice.
- **`replay` loads the whole file into memory** so it can sort by time, and takes cost only from the
  `cost_usd` you put in the trace.
- It decides from timestamps on events, so it is deterministic and easy to test: replay a
  recorded trace and you get the same answer.
