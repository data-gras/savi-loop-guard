"""Command line:  savi-loop-guard demo | replay FILE | --version   (or  python -m loop_guard ...)."""
import argparse
import logging
import sys
from pathlib import Path

from loop_guard import __version__
from loop_guard.demo import run_demo

USAGE = """savi-loop-guard {version}

usage:
  savi-loop-guard demo                 run a 10-second simulation (no keys, no network)
  savi-loop-guard replay --sample      replay a bundled example trace
  savi-loop-guard replay TRACE.jsonl   run your own recorded trace through the guard (try --help)
  savi-loop-guard --version
"""


def _replay_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="savi-loop-guard replay",
        description="Replay a JSON-lines trace of tool calls and report what the guard would have caught. "
                    "Arguments are fingerprinted locally and never printed.",
    )
    parser.add_argument("trace", nargs="?",
                        help="JSON-lines file, one tool call per line ('-' reads standard input)")
    parser.add_argument("--sample", action="store_true",
                        help="replay the small synthetic trace bundled with the package (no file needed)")
    parser.add_argument("--mode", choices=["shadow", "enforce"], default="shadow",
                        help="shadow (default) reports what would be refused; enforce counts the refusals as real")
    parser.add_argument("--call-limit", type=int, default=20, help="calls allowed per window (default 20)")
    parser.add_argument("--window", type=float, default=30, help="window in seconds (default 30)")
    parser.add_argument("--pause", type=float, default=120, help="pause length in seconds (default 120)")
    parser.add_argument("--repeat-limit", type=int, default=5,
                        help="identical calls allowed within the repeat window (default 5)")
    parser.add_argument("--preset", choices=["balanced", "strict"], default="balanced",
                        help="for calls with no arguments: balanced (default) only warns; strict refuses a tool "
                             "called over 5 times an hour, as 0.1.0 did")
    parser.add_argument("--json", action="store_true", help="print JSON instead of text")
    parser.add_argument("--fail-on-flags", action="store_true",
                        help="exit with status 1 if any call would have been refused (for CI)")
    return parser


def run_replay_command(argv: "list[str]") -> int:
    from loop_guard.detector import LoopGuard
    from loop_guard.replay import render_json, render_text, run_replay

    try:
        args = _replay_parser().parse_args(argv)
    except SystemExit as exit_request:        # argparse already printed the problem or the help text
        return exit_request.code if isinstance(exit_request.code, int) else 2

    if args.sample:
        args.trace = str(Path(__file__).with_name("sample_trace.jsonl"))
    elif not args.trace:
        print("error: give a trace file (or --sample). See: savi-loop-guard replay --help", file=sys.stderr)
        return 2

    logging.getLogger("loop_guard").setLevel(logging.ERROR)   # the replay prints its own, tidier summary
    try:
        guard = LoopGuard(mode=args.mode, velocity_call_limit=args.call_limit, velocity_window_seconds=args.window,
                          pause_seconds=args.pause, structural_call_limit=args.repeat_limit, preset=args.preset)
    except ValueError as problem:
        print(f"error: {problem}", file=sys.stderr)
        return 2

    try:
        if args.trace == "-":
            result = run_replay(sys.stdin, guard)
        else:
            with open(args.trace, encoding="utf-8") as handle:
                result = run_replay(handle, guard)
    except OSError as problem:
        print(f"error: cannot read {args.trace}: {problem.strerror or problem}", file=sys.stderr)
        return 2
    except UnicodeDecodeError:
        print(f"error: {args.trace} is not a UTF-8 text file", file=sys.stderr)
        return 2

    if result.calls_replayed == 0:
        print(f"error: no usable calls in {args.trace} ({result.lines_read} lines read).", file=sys.stderr)
        for problem in result.problems:
            print(f"  {problem}", file=sys.stderr)
        print("Each line needs agent_id, tool and timestamp. See: savi-loop-guard replay --help", file=sys.stderr)
        return 2

    print(render_json(result, args.trace) if args.json else render_text(result, args.trace))
    return 1 if (args.fail_on_flags and result.would_refuse_any) else 0


def main(argv: "list[str] | None" = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] in ("demo", "--demo"):
        logging.getLogger("loop_guard").setLevel(logging.ERROR)   # the demo prints its own, tidier summary
        run_demo()
        return 0
    if args and args[0] == "replay":
        return run_replay_command(args[1:])
    if args and args[0] in ("--version", "-V"):
        print(__version__)
        return 0
    print(USAGE.format(version=__version__))
    return 0 if not args or args[0] in ("-h", "--help") else 2


if __name__ == "__main__":
    sys.exit(main())
