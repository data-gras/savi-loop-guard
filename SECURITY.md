# Security Policy

## Scope

`savi-loop-guard` is a small, dependency-free detector that runs inside your
process. It touches the outside world in three places only, and only when you
ask it to:

- **Alerts** (`loop_guard.alerts`) send to the URLs, SMTP server and keys you
  pass in. Nothing else in the package uses the network; a test checks this.
- **The audit log** appends to the file you name in `audit_path`.
- **`replay`** reads the trace file you name.

It never reads environment variables or credentials on its own: any secret it
uses is one you pass in. That keeps the realistic attack surface narrow
(mainly: could a crafted `CallEvent` or trace line cause a crash, excessive
memory/CPU use, or an incorrect result an application might rely on for
safety), but "narrow" isn't "none"; please still report anything that looks
like a real vulnerability rather than assuming it's out of scope.

## Supported versions

Only the latest published version on PyPI is supported. Given this package
has no dependency tree of its own, a fix ships as the next patch release,
not a series of backports.

## Reporting a vulnerability

Please **do not** open a public GitHub issue for a security concern.

Instead, email **contact@datagras.com** with a description of the issue and,
if possible, steps to reproduce it. You should get an acknowledgment within
a few business days. Once a fix is confirmed, we'll coordinate on
disclosure timing with you before anything is made public.

## What we consider in-scope

- A crafted or adversarial `CallEvent` sequence that crashes `record()`,
  `check()`, `check_call()` or `check_before_call()` instead of returning
  normally or raising the documented `LoopDetected`.
- A trace line that crashes `savi-loop-guard replay` instead of being skipped
  with a reason.
- A way to make a signed webhook or audit line verify after it was changed,
  without the secret.
- A resource-exhaustion issue (unbounded memory/CPU growth) from realistic
  input sizes.
- Anything in the package outside `loop_guard.alerts` that makes a network
  call, or anything that reads environment data it has no documented reason
  to. Either would break a promise this package makes.
