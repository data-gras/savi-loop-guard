"""Alerts (signed webhook, Slack, PagerDuty, email, cooldown, never-break-the-agent) and the audit trail."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from loop_guard import LoopGuard, alerts
from loop_guard.audit import verify_line
from tests.helpers import call


# A tiny local web server that records what it is sent

@pytest.fixture
def server():
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            received.append({"body": body, "headers": dict(self.headers)})
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}/", received
    httpd.shutdown()


def trip_rate(guard, agent="x"):
    """Make the call-rate rule fire (limit must be 5)."""
    for i in range(6):
        guard.check_call(call(agent, i, tool=f"t{i}"))


def inline(guard):
    guard.alerter.background = False   # run notifiers on this thread so tests need no waiting
    return guard


# The alert itself

def test_alert_has_the_documented_fields():
    got = []
    guard = inline(LoopGuard(velocity_call_limit=5, mode="enforce", notifiers=[got.append]))
    trip_rate(guard)
    alert = got[0]
    assert alert["event_type"] == "loop_detected"
    assert alert["severity"] == "needs_action"
    assert alert["metadata"]["rule"] == "velocity_loop" and alert["metadata"]["agent_id"] == "x"
    assert {"summary", "occurred_at", "incident_url"} <= alert.keys()


def test_shadow_alerts_say_nothing_was_blocked():
    got = []
    guard = inline(LoopGuard(velocity_call_limit=5, notifiers=[got.append]))
    trip_rate(guard)
    assert got[0]["severity"] == "info"
    assert "shadow" in got[0]["summary"]


def test_signals_do_not_alert():
    got = []
    guard = inline(LoopGuard(tool_hammer_limit=2, notifiers=[got.append]))
    for i in range(5):
        guard.check_call(call("a", i * 10, tool="fetch_page", args={"u": i}))
    assert got == []


def test_one_loop_is_one_alert_not_a_flood():
    got = []
    guard = inline(LoopGuard(velocity_call_limit=5, alert_cooldown_seconds=300, notifiers=[got.append]))
    trip_rate(guard)
    for i in range(6, 12):
        guard.check_call(call("x", 130 + i, tool=f"t{i}"))       # pause over, same agent trips again soon after
    assert len(got) == 1
    guard.check_call(call("x", 1000, tool="t"))                  # well past the cooldown
    for i in range(6):
        guard.check_call(call("x", 1000 + i, tool=f"u{i}"))
    assert len(got) == 2


def test_a_broken_notifier_never_breaks_the_agent():
    def explode(alert):
        raise RuntimeError("slack is down")

    guard = inline(LoopGuard(velocity_call_limit=5, mode="enforce", notifiers=[explode]))
    trip_rate(guard)  # must not raise


def test_alerts_are_sent_in_the_background_so_a_slow_endpoint_cannot_slow_the_agent():
    release, started = threading.Event(), threading.Event()

    def slow(alert):
        started.set()
        release.wait(timeout=5)

    guard = LoopGuard(velocity_call_limit=5, notifiers=[slow])   # background is the default
    begin = time.perf_counter()
    trip_rate(guard)
    assert time.perf_counter() - begin < 1.0                     # returned while the notifier is still blocked
    assert started.wait(timeout=2)
    release.set()


# Ready-made notifiers

def test_signed_webhook_delivers_json_with_a_valid_signature(server):
    url, received = server
    guard = inline(LoopGuard(velocity_call_limit=5, notifiers=[alerts.webhook(url, secret="s3cret")]))
    trip_rate(guard)
    sent = received[0]
    signature = sent["headers"][alerts.SIGNATURE_HEADER]
    assert alerts.verify_signature(sent["body"], signature, "s3cret")
    assert not alerts.verify_signature(sent["body"] + b" ", signature, "s3cret")   # tampered body
    assert not alerts.verify_signature(sent["body"], signature, "wrong-secret")
    assert json.loads(sent["body"])["event_type"] == "loop_detected"


def test_webhook_without_a_secret_sends_no_signature(server):
    url, received = server
    guard = inline(LoopGuard(velocity_call_limit=5, notifiers=[alerts.webhook(url)]))
    trip_rate(guard)
    assert alerts.SIGNATURE_HEADER not in received[0]["headers"]


def test_slack_gets_a_text_message(server):
    url, received = server
    guard = inline(LoopGuard(velocity_call_limit=5, notifiers=[alerts.slack(url)]))
    trip_rate(guard)
    assert "Loop Guard" in json.loads(received[0]["body"])["text"]


def test_pagerduty_gets_an_events_v2_trigger(server):
    url, received = server
    guard = inline(LoopGuard(velocity_call_limit=5, mode="enforce", notifiers=[alerts.pagerduty("KEY123", url=url)]))
    trip_rate(guard)
    body = json.loads(received[0]["body"])
    assert body["routing_key"] == "KEY123" and body["event_action"] == "trigger"
    assert body["payload"]["severity"] == "error" and body["payload"]["source"] == "loop-guard:x"


def test_email_is_sent_through_smtp(monkeypatch):
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None): sent.append(("connect", host, port))
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self): sent.append(("tls",))
        def login(self, user, password): sent.append(("login", user))
        def send_message(self, message): sent.append(("message", message["To"], message["Subject"]))

    monkeypatch.setattr(alerts.smtplib, "SMTP", FakeSMTP)
    notify = alerts.email("smtp.example.com", "guard@example.com", ["a@example.com", "b@example.com"],
                          username="u", password="p")
    guard = inline(LoopGuard(velocity_call_limit=5, notifiers=[notify]))
    trip_rate(guard)
    assert ("connect", "smtp.example.com", 587) in sent and ("tls",) in sent and ("login", "u") in sent
    assert any(s[0] == "message" and s[1] == "a@example.com, b@example.com" and "Loop Guard" in s[2] for s in sent)


@pytest.mark.parametrize("bad_url", ["http://example.com/hook", "ftp://example.com", "example.com/hook"])
def test_plain_http_to_the_internet_is_refused(bad_url):
    with pytest.raises(ValueError, match="https"):
        alerts.webhook(bad_url)


# Audit trail

def read(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_flags_are_written_to_the_audit_log(tmp_path):
    log = tmp_path / "audit.jsonl"
    guard = LoopGuard(velocity_call_limit=5, audit_path=str(log))
    trip_rate(guard)
    record = read(log)[0]
    assert record["kind"] == "trip" and record["rule"] == "velocity_loop" and record["agent_id"] == "x"


def test_with_a_secret_every_line_verifies_and_an_edited_line_does_not(tmp_path):
    log = tmp_path / "audit.jsonl"
    guard = LoopGuard(velocity_call_limit=5, audit_path=str(log), audit_secret="k")
    trip_rate(guard)
    guard.update_limits(actor="alice", pause_seconds=60)
    lines = log.read_text().splitlines()
    assert len(lines) >= 2 and all(verify_line(line, "k") for line in lines)
    assert not any(verify_line(line, "other-key") for line in lines)
    edited = lines[0].replace('"x"', '"someone-else"')
    assert not verify_line(edited, "k")


def test_limit_and_mode_changes_record_who_changed_what(tmp_path):
    log = tmp_path / "audit.jsonl"
    guard = LoopGuard(audit_path=str(log))
    guard.update_limits(actor="alice", velocity_call_limit=50)
    guard.set_mode("enforce", actor="bob")
    changed, mode = read(log)
    assert changed["kind"] == "limits_changed" and changed["actor"] == "alice"
    assert changed["changes"] == {"velocity_call_limit": [20, 50]}
    assert mode["kind"] == "mode_changed" and mode["actor"] == "bob"
    assert mode["changes"] == {"mode": ["shadow", "enforce"]}


def test_an_unwritable_audit_path_never_breaks_the_agent(tmp_path):
    guard = LoopGuard(velocity_call_limit=5, mode="enforce", audit_path=str(tmp_path / "no" / "such" / "dir.jsonl"))
    trip_rate(guard)  # must not raise
