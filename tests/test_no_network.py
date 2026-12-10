"""The README says the guard sends nothing over the network unless you switch on an alert. These tests hold it to that.

alerts.py is the one module allowed to use the network, and only when a notifier is configured.
"""
import ast
import socket
import smtplib
import urllib.request
from pathlib import Path

import pytest

from loop_guard import LoopDetected, LoopGuard
from loop_guard.replay import run_replay
from tests.helpers import call

NETWORK_MODULES = {"socket", "ssl", "http", "urllib", "urllib3", "requests", "httpx", "aiohttp", "websockets",
                   "smtplib", "ftplib", "xmlrpc", "subprocess", "boto3", "grpc"}
ALLOWED_TO_USE_NETWORK = {"alerts.py"}
STRING_ONLY = {"urllib.parse"}   # splits a URL into parts; sends nothing (rules.py reads a URL's host with it)
PACKAGE = Path(__file__).resolve().parent.parent / "loop_guard"


def _imported_modules(path: Path) -> set:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
    return {m for m in found if m.split(".")[0] in NETWORK_MODULES and m not in STRING_ONLY}


def test_only_the_alerts_module_imports_a_network_module():
    sources = list(PACKAGE.rglob("*.py"))
    assert len(sources) > 5, f"found only {len(sources)} source files under {PACKAGE}: wrong folder?"
    offenders = {p.name: _imported_modules(p) for p in sources if p.name not in ALLOWED_TO_USE_NETWORK}
    assert not any(offenders.values()), {k: v for k, v in offenders.items() if v}


@pytest.fixture
def network_forbidden(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("loop-guard used the network")
    for target, name in ((socket, "socket"), (socket, "create_connection"), (socket, "getaddrinfo"),
                         (urllib.request, "urlopen"), (smtplib, "SMTP")):
        monkeypatch.setattr(target, name, forbidden)


def test_a_guard_with_no_notifiers_never_touches_the_network(network_forbidden, tmp_path):
    # fail_open=False: the default would swallow the "used the network" error and hide it from this test.
    guard = LoopGuard(mode="enforce", velocity_call_limit=3, fail_open=False,
                      audit_path=str(tmp_path / "audit.jsonl"))
    for i in range(10):
        guard.check_call(call("bot", i, tool="search", args={"q": "same"}))
    guard.add_spend("bot", 0.01, 10)
    guard.check()
    guard.report().text()
    guard.call_tree()

    @guard.protect(agent_id="bot")
    def search(q):
        return q
    for _ in range(3):
        try:
            search("x")
        except LoopDetected:
            pass


def test_replay_never_touches_the_network(network_forbidden):
    sample = (PACKAGE / "sample_trace.jsonl").read_text(encoding="utf-8").splitlines()
    assert run_replay(sample, LoopGuard(fail_open=False)).calls_replayed > 0
