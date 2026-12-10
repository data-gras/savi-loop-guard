"""Report, call tree, passive audit, tool-name matching, thread safety, the demo and the command line."""
import threading

from loop_guard import LoopGuard, LoopType, __version__
from loop_guard.__main__ import main
from loop_guard.detector import _tool_tokens
from tests.helpers import call


# Report

def test_report_counts_calls_flags_and_avoidable_spend():
    guard = LoopGuard()   # shadow
    for i in range(8):
        decision = guard.check_call(call("stuck", i * 4, tool="search_web", args={"q": "same"}))
        guard.add_spend("stuck", 0.01)                         # the call ran, so it cost money
    stats = guard.report().agents["stuck"]
    assert stats.calls == 8
    assert stats.would_refuse == 3 and stats.refused == 0      # calls 6, 7, 8
    assert stats.avoidable_usd == 0.03 and stats.spent_usd == 0.08
    assert stats.reasons["structural_loop"] == 3


def test_report_text_and_dict_are_readable():
    guard = LoopGuard(mode="enforce")
    guard.check_call(call("a", 0, tool="t"))
    report = guard.report()
    assert "ENFORCE mode" in report.text() and "a" in report.text()
    assert report.as_dict()["agents"]["a"]["calls"] == 1
    assert "No calls" in LoopGuard().report().text()


def test_enforced_refusals_do_not_count_as_avoidable_spend_when_the_call_never_ran():
    guard = LoopGuard(velocity_call_limit=5, mode="enforce")
    for i in range(8):
        guard.check_call(call("x", i, tool=f"t{i}"))           # no add_spend: refused calls cost nothing
    stats = guard.report().agents["x"]
    assert stats.refused == 3 and stats.avoidable_usd == 0


# Call tree

def test_call_tree_shows_who_called_whom_and_marks_flagged_calls():
    guard = LoopGuard()
    guard.check_call(call("planner", 0, tool="plan", span="s1"))
    guard.check_call(call("researcher", 5, tool="search", parent="s1", span="s2"))
    guard.check_call(call("planner", 10, tool="plan_again", parent="s2", span="s3"))   # A -> B -> A
    tree = guard.call_tree()
    assert "- planner  plan" in tree
    assert "  - researcher  search" in tree
    assert "    - planner  plan_again   [!] agents_calling_each_other" in tree
    assert guard.call_tree("s2").startswith("- researcher")
    assert LoopGuard().call_tree() == "(no calls recorded)"


def test_a_child_that_arrives_before_its_parent_is_still_linked():
    guard = LoopGuard()
    guard.record(call("b", 5, parent="s1", span="s2"))
    guard.record(call("a", 0, span="s1"))
    assert "  - b" in guard.call_tree()


# Passive audit (the original API) still works and is bounded

def test_check_is_an_audit_of_remembered_history_and_only_remembers_max_history_calls():
    guard = LoopGuard(velocity_call_limit=5, max_history=100)
    for i in range(6):
        guard.record(call("a", i))
    assert [i["type"] for i in guard.check()] == [LoopType.VELOCITY]
    for i in range(200):
        guard.record(call("b", 10_000 + i * 60))
    assert len(guard._events) == 100


# Tool names

def test_tool_names_match_across_naming_styles():
    expected = {"search", "web"}
    for name in ["search_web", "searchWeb", "search-web", "search.web", "Search_Web_v2", "SEARCH WEB"]:
        assert _tool_tokens(name) == expected, name
    assert _tool_tokens("github.search_issues") == {"github", "search", "issues"}


# Thread safety

def test_the_guard_can_be_shared_between_threads():
    guard = LoopGuard(velocity_call_limit=10_000, tool_hammer_limit=10 ** 9)
    errors = []

    def worker(agent):
        try:
            for i in range(500):
                guard.check_call(call(agent, i, tool="read_file", args={"i": i}))
        except Exception as exc:   # pragma: no cover - only runs if something is wrong
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(f"agent-{n}",)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert sum(s.calls for s in guard.report().agents.values()) == 4000


# Demo and command line

def test_demo_tells_the_whole_story(capsys):
    assert main(["demo"]) == 0
    out = capsys.readouterr().out
    assert "healthy-reader" in out and "no false alarms" in out
    assert "SHADOW mode" in out and "ENFORCE mode" in out
    assert "The pause cleared by itself" in out and "was allowed" in out
    assert "would block: 3" in out and "blocked: 3" in out             # the stuck searcher, both modes
    assert "avoidable" in out
    assert "a projection, not a bill" in out and "list price" in out
    assert "The 8 calls the guard would refuse here: $1.18 ($0.15 cached)" in out
    assert "costs about $133 an hour" in out and "($17 cached)" in out
    assert "wrap your own tool with one decorator" in out


def test_cli_version_help_and_unknown_command(capsys):
    assert main(["--version"]) == 0 and capsys.readouterr().out.strip() == __version__
    assert main([]) == 0 and "usage" in capsys.readouterr().out
    assert main(["nonsense"]) == 2
