"""The replay command: reading messy real-world traces, reporting honestly, and never showing arguments."""
import io
import json
from pathlib import Path

import pytest

from loop_guard.__main__ import main
from loop_guard.replay import parse_line, render_text, run_replay

SAMPLE = Path(__file__).resolve().parent.parent / "loop_guard" / "sample_trace.jsonl"


def line(**fields):
    base = {"agent_id": "a", "tool": "search_web", "timestamp": "2026-01-01T09:00:00Z"}
    return json.dumps({**base, **fields})


# Reading one line

def test_a_minimal_line_needs_only_agent_tool_and_timestamp():
    event, cost, tokens, _ = parse_line(line(), 1)
    assert (event.agent_id, event.tool_call, cost, tokens) == ("a", "search_web", 0.0, 0)
    assert event.args_hash is None and event.span_id == "line-1"


@pytest.mark.parametrize("fields", [
    {"agent": "a", "tool_call": "t", "time": "2026-01-01T00:00:00Z"},
    {"agent_id": "a", "tool_name": "t", "ts": "2026-01-01T00:00:00+00:00"},
])
def test_common_field_aliases_are_accepted(fields):
    event, *_ = parse_line(json.dumps(fields), 1)
    assert (event.agent_id, event.tool_call) == ("a", "t")


def test_timestamps_may_be_iso_text_epoch_seconds_or_epoch_milliseconds_and_default_to_utc():
    seconds, *_ = parse_line(line(timestamp=1767258000), 1)
    millis, *_ = parse_line(line(timestamp=1767258000000), 1)
    naive, *_ = parse_line(line(timestamp="2026-01-01T09:00:00"), 1)
    assert seconds.timestamp == millis.timestamp
    assert naive.timestamp.utcoffset().total_seconds() == 0


def test_identical_arguments_give_identical_fingerprints_regardless_of_key_order():
    one, *_ = parse_line(line(args={"q": "x", "n": 1}), 1)
    two, *_ = parse_line(line(args={"n": 1, "q": "x"}), 2)
    other, *_ = parse_line(line(args={"q": "y", "n": 1}), 3)
    assert one.args_hash == two.args_hash != other.args_hash


def test_a_precomputed_args_hash_is_used_as_given():
    event, *_ = parse_line(line(args_hash="abc123"), 1)
    assert event.args_hash == "abc123"


@pytest.mark.parametrize("text,reason", [
    ("{not json", "not valid JSON"),
    ("[1, 2]", "expected a JSON object"),
    (json.dumps({"tool": "t", "timestamp": "2026-01-01T00:00:00Z"}), "no agent_id"),
    (json.dumps({"agent_id": "a", "tool": "t"}), "timestamp is missing"),
    (json.dumps({"agent_id": "a", "tool": "t", "timestamp": "yesterday"}), "not ISO 8601"),
])
def test_unusable_lines_say_why(text, reason):
    with pytest.raises(ValueError, match=reason):
        parse_line(text, 1)


# Replaying many lines

def test_bad_lines_are_skipped_counted_and_explained_without_stopping_the_replay():
    lines = [line(), "{broken", "", line(timestamp="2026-01-01T09:01:00Z"), json.dumps({"agent_id": "a"})]
    result = run_replay(lines)
    assert result.calls_replayed == 2 and result.skipped == 2 and result.lines_read == 4   # the blank line is ignored
    assert result.problems[0].startswith("line 2: not valid JSON")
    assert result.problems[1].startswith("line 5:")


def test_lines_out_of_order_in_the_file_are_replayed_in_time_order():
    # Six identical searches, written to the file newest first. Replayed in time order they trip on the 6th.
    stamps = [f"2026-01-01T09:0{i}:00Z" for i in range(6)]
    result = run_replay([line(args={"q": "same"}, timestamp=t) for t in reversed(stamps)])
    first = result.first_flags[0]
    assert first.rule == "structural_loop" and first.when.minute == 5


def test_costs_in_the_trace_become_spend_and_avoidable_spend():
    lines = [line(args={"q": "same"}, timestamp=f"2026-01-01T09:0{i}:00Z", cost_usd=0.01) for i in range(8)]
    stats = run_replay(lines).report.agents["a"]
    assert stats.spent_usd == pytest.approx(0.08)
    assert stats.avoidable_usd == pytest.approx(0.03)          # calls 6, 7 and 8 would have been refused


def test_the_sample_trace_tells_the_intended_story():
    with open(SAMPLE, encoding="utf-8") as handle:
        result = run_replay(handle)
    agents = result.report.agents
    assert result.skipped == 0 and result.calls_replayed == 96
    assert agents["report-writer"].would_refuse == 0 and not agents["report-writer"].reasons     # healthy: untouched
    assert agents["support-bot"].reasons["structural_loop"] == 9                                 # the stuck searcher
    assert agents["crawler"].reasons["velocity_loop"] == 1                                       # the burst
    assert result.would_refuse_any


def test_shadow_replay_blocks_nothing_and_enforce_replay_counts_refusals():
    lines = [line(args={"q": "same"}, timestamp=f"2026-01-01T09:0{i}:00Z") for i in range(8)]
    from loop_guard import LoopGuard
    shadow = run_replay(lines, LoopGuard(mode="shadow")).report.agents["a"]
    enforce = run_replay(lines, LoopGuard(mode="enforce")).report.agents["a"]
    assert (shadow.refused, shadow.would_refuse) == (0, 3)
    assert (enforce.refused, enforce.would_refuse) == (3, 3)


def test_the_output_never_contains_the_arguments():
    secret = "customer-passport-X1234567"
    lines = [line(args={"query": secret}, timestamp=f"2026-01-01T09:0{i}:00Z") for i in range(8)]
    result = run_replay(lines)
    assert secret not in render_text(result, "trace.jsonl")
    assert secret not in json.dumps(result.report.as_dict())


# The command line

def test_cli_replay_prints_a_report_and_exits_zero(capsys):
    assert main(["replay", str(SAMPLE)]) == 0
    out = capsys.readouterr().out
    assert "96 calls from 3 agents" in out and "SHADOW mode" in out
    assert "support-bot" in out and "First time each flag fired" in out
    assert "not shown or stored" in out


def test_cli_sample_flag_replays_the_bundled_trace_with_no_file_argument(capsys):
    assert main(["replay", "--sample"]) == 0
    out = capsys.readouterr().out
    assert "96 calls from 3 agents" in out and "support-bot" in out


def test_cli_needs_a_file_or_the_sample_flag(capsys):
    assert main(["replay"]) == 2
    assert "give a trace file (or --sample)" in capsys.readouterr().err


def test_cli_json_output_is_valid_json_with_the_headline_facts(capsys):
    assert main(["replay", str(SAMPLE), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["calls_replayed"] == 96 and data["would_refuse_any"] is True
    assert data["report"]["agents"]["support-bot"]["would_refuse"] == 9


def test_cli_fail_on_flags_exits_one_only_when_something_would_be_refused(capsys, tmp_path):
    assert main(["replay", str(SAMPLE), "--fail-on-flags"]) == 1
    clean = tmp_path / "clean.jsonl"
    clean.write_text(line() + "\n")
    assert main(["replay", str(clean), "--fail-on-flags"]) == 0


def test_cli_settings_change_the_verdict(capsys, tmp_path):
    trace = tmp_path / "t.jsonl"
    trace.write_text("\n".join(line(args={"q": "same"}, timestamp=f"2026-01-01T09:0{i}:00Z") for i in range(8)))
    assert main(["replay", str(trace), "--fail-on-flags"]) == 1
    assert main(["replay", str(trace), "--fail-on-flags", "--repeat-limit", "20"]) == 0


def test_cli_reads_standard_input_with_a_dash(capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(line() + "\n"))
    assert main(["replay", "-"]) == 0
    assert "1 calls from 1 agent" in capsys.readouterr().out


def test_cli_explains_a_missing_file(capsys):
    assert main(["replay", "/no/such/file.jsonl"]) == 2
    assert "cannot read" in capsys.readouterr().err


def test_cli_explains_a_file_with_no_usable_lines(capsys, tmp_path):
    bad = tmp_path / "bad.jsonl"
    bad.write_text("hello\n{}\n")
    assert main(["replay", str(bad)]) == 2
    err = capsys.readouterr().err
    assert "no usable calls" in err and "line 1" in err and "agent_id, tool and timestamp" in err


def test_cli_rejects_out_of_range_settings_with_a_plain_message(capsys):
    assert main(["replay", str(SAMPLE), "--pause", "5"]) == 2
    assert "pause_seconds must be between 30 and 3600" in capsys.readouterr().err


def test_cli_help_works(capsys):
    assert main(["replay", "--help"]) == 0
    assert "fingerprinted locally" in capsys.readouterr().out
