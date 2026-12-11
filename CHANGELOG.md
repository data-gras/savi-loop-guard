# Changelog

## 0.3.1

### Fixed
- **`allowed_domains` let `https://evil.com\@api.stripe.com` through.** Python's `urlsplit` reads the host as
  `api.stripe.com`, but `requests` connects to `evil.com`. The rule now refuses any URL with a backslash, a space,
  a control character or a `user@` part, and any scheme other than `http` and `https`.
- **`max` and `approval_above` let negative values through,** so `refund(amount=-50000)` passed a cap of 5000.
  Both rules now refuse values below a minimum, reported as `below_min`.

### Changed
- `Rule.max` and `Rule.approval_above` take `min=` (default 0; `"min"` in JSON). Pass `min=None` to keep the
  0.3.0 behaviour for arguments that can be negative.
- `https://user@api.stripe.com/` is now refused. It used to pass because the host is allowed.

## 0.3.0

### Added
- **Tool rules.** `Rule.max`, `Rule.allowed_domains` and `Rule.approval_above` check a call's arguments
  before it runs, through the same `@guard.protect` decorator. Load them from JSON with `load_rules`.
  They follow the guard's shadow or enforce mode, or their own `mode`. See "Rules on what a tool may do" in the README.
- `approver=`: a function asked when an enforcing approval rule trips; only `True` lets the call run.
- `RuleBroken`, raised for a refused rule. It is a `LoopDetected`, so existing handlers still catch it.
- `check_call(event, arguments=...)` and `check_before_call(event, arguments=...)` check rules without the decorator.
- `guard.update_rules(rules, actor=...)`, written to the audit file with the rules before and after.

### Changed
- Logs, the audit file and alerts keep one cooldown per rule, not one per kind of flag, so two different
  rules broken by the same agent are both recorded.
- Alerts for a broken rule have `event_type` `"rule_broken"`; loop alerts keep `"loop_detected"`.
- When several rules refuse one call, the reason given is a hard refusal before "needs approval".

## 0.2.1

- The demo's last hint now says "wrap your own tool with one decorator". It said "one line" and then showed three.
- README: Codespaces visitors are told to type `savi-loop-guard demo` once the terminal is ready.
- evidence/README.md: writing to the cache costs more than list input, so a real call can cost slightly more than
  the list-price figure. The real cost usually sits between the two figures.
- Packaging: the licence is now a plain `license = "MIT"` with `license-files`, the form setuptools 77 and later expect. The old table form stops building in February 2027.

## 0.2.0

Fixes three problems found in 0.1.0 and adds everything needed to try the guard safely.

### Fixed
- **The guard now forgives.** In 0.1.0 a burst or repeat kept the agent blocked for hours,
  and a trip on one tool also blocked unrelated tools. Now a call is judged on its own, an
  agent that trips the call-rate rule is paused for `pause_seconds` and released
  automatically, and old calls fall out of memory.
- **Same tool with different arguments is no longer a loop.** Repeats are counted per
  (tool, arguments). Pass `args_hash` (or use `@guard.protect`, which does it for you).
- **A repeat that is getting new answers is no longer a loop.** The same tool with the same
  arguments is refused only while its results have stopped changing (the last 5 identical) or
  are not recorded. A job-status poll that reports progress is allowed.
- **The repeat rule no longer refuses calls with no arguments.** Counting by tool name refused
  calls at the 6th, even six reads of six different files: on public agent runs, that limit stopped 819 of 1,153 runs
  without a clear loop (71%). By default such calls now get a `name_only_repeats` warning
  above 10 an hour and a one-time log line instead. The speed rule still applies to them.
  `preset="strict"` keeps 0.1.0's limit of 5. See "Measured on public agent runs" in the README.
- **Checks no longer slow down as an agent runs longer.** Memory per agent is bounded.

### Changed (read before upgrading)
- Default `velocity_call_limit` is now **20** calls per 30s (was 5), matching the hosted product.
- `check_before_call()` raises only for the call being made (or while the agent is paused),
  not for anything in the agent's past. `check()` is unchanged: it audits remembered history.
- `record()` remembers the newest `max_history` (10,000) calls instead of all of them.
- The same agent and rule is logged, audited and alerted once per `alert_cooldown_seconds`,
  not once per call. `report()` still counts every occurrence.
- `tool_hammer_limit` defaults to 50 (signal only), so a busy healthy agent is not flagged.
- A guard in shadow mode logs one WARNING when it is created, so Python's default logging shows it.
- `check()` takes the guard's lock, so it is safe to call while another thread records calls.
- Calls with no arguments are no longer refused by the repeat rule (`name_only_call_limit=None`).
  To keep 0.1.0's behaviour, use `preset="strict"`.
- The same-arguments rule allows a repeat whose results are still changing. Set
  `same_result_limit=None` to refuse on the count alone, as 0.1.0 did.

### Added
- `mode="shadow"` (default) and `mode="enforce"`, `check_call()` returning a `Decision`,
  and `@guard.protect(agent_id=...)` for sync and async functions.
- Timed pause, `max_steps`, `max_cost_usd`, `fail_open`, validated limits, `update_limits()`.
- Signals that never refuse a call: spike score with a 24h spend projection, tool hammering,
  circular tool use, recursion, agents calling each other.
- Alerts: signed webhook, Slack, PagerDuty, email, or your own function. These are the only part of the
  package that uses the network, and only when you configure one; a test checks that nothing else does.
- JSON-lines audit log with optional HMAC signatures.
- `guard.report()` (including "would have blocked / avoidable cost") and `guard.call_tree()`.
- `savi-loop-guard demo`: a 10-second simulation, no keys or network. Its dollar figures are a
  labelled projection: each call is priced at the median cost of one tool call measured in public
  Claude Code runs on Claude Opus 4.5, at list price.
- `savi-loop-guard replay TRACE.jsonl` (or `--sample`): run your own recorded trace through the guard and see
  what it would have caught (`--json`, `--fail-on-flags` for CI, and every limit as an option).
- A devcontainer, so "Open in Codespaces" gives a ready-to-run browser workspace.
- `examples/`: five runnable, offline examples and a sample trace, all exercised by the test suite.
- `LoopDetected` now explains itself in plain words (`str(e)`) and carries `.summary`.
- `same_result` signal: a tool returning the same result 5 times in a row. `@guard.protect` records results
  (as a short hash) automatically; otherwise call `guard.record_result()`. Replay reads a `result` field.
  `same_result_action="refuse"` makes it refuse. `record_result()` takes the call's `args_hash`.
- `repeats_with_new_results` signal: a repeat past the limit that was allowed because its results changed.
- `preset="balanced"` (default) or `"strict"`, also as `replay --preset`.

## 0.1.0
First release: passive velocity and structural loop checks.
