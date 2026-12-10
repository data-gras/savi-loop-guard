"""
loop_guard/alerts.py - tell a human when the guard flags something. Standard library only.

A notifier is just a function that takes one alert dict. Four ready-made ones are
included (signed webhook, Slack, PagerDuty, email), and you can pass any function of
your own. The alert is a plain dict (see build_alert), so it is easy to reshape for any receiver.

Safety rules the Alerter enforces:
  - alerts are sent on a background thread, so a slow endpoint never slows your agent
  - a failing notifier is logged and swallowed, it never raises into your agent
  - the same (agent, flag) pair alerts at most once per cooldown, so a loop is one page, not a thousand
"""
import hmac
import json
import logging
import smtplib
import threading
import urllib.request
from datetime import datetime
from email.message import EmailMessage
from hashlib import sha256
from typing import Callable, Optional
from urllib.parse import urlparse

from loop_guard.decisions import RULE_KINDS, Trip

logger = logging.getLogger("loop_guard")

SIGNATURE_HEADER = "X-Loop-Guard-Signature"
PAGERDUTY_EVENTS_URL = "https://events.pagerduty.com/v2/enqueue"


def build_alert(trip: Trip, occurred_at: datetime) -> dict:
    """The dict every notifier receives."""
    metadata = {k: v for k, v in trip.details.items() if k not in ("type", "agent_id")}
    return {
        "event_type": "rule_broken" if trip.kind in RULE_KINDS else "loop_detected",
        "severity": "needs_action" if trip.enforced else "info",   # info = shadow mode, nothing was blocked
        "summary": ("" if trip.enforced else "[shadow: not blocking] ") + trip.summary,
        "occurred_at": occurred_at.isoformat(),
        "incident_url": None,
        "metadata": {"rule": trip.kind.value, "agent_id": trip.agent_id,
                     "enforced": trip.enforced, **metadata},
    }


class Alerter:
    def __init__(self, notifiers: "Optional[list[Callable]]" = None, cooldown_seconds: float = 300,
                 background: bool = True) -> None:
        self.notifiers = list(notifiers or [])
        self.cooldown_seconds = cooldown_seconds
        self.background = background            # tests switch this off to run notifiers inline
        self._last_sent: dict = {}              # (agent, rule) -> time of the last alert

    def send(self, trip: Trip, now: datetime) -> None:
        if not self.notifiers:
            return
        key = (trip.agent_id, trip.kind, trip.details.get("rule"))
        last = self._last_sent.get(key)
        if last is not None and 0 <= (now - last).total_seconds() < self.cooldown_seconds:
            return
        self._last_sent[key] = now

        alert = build_alert(trip, now)
        for notify in self.notifiers:
            if self.background:
                threading.Thread(target=self._run, args=(notify, alert), daemon=True).start()
            else:
                self._run(notify, alert)

    @staticmethod
    def _run(notify: Callable, alert: dict) -> None:
        try:
            notify(alert)
        except Exception:
            logger.warning("loop-guard notifier failed", exc_info=True)


# Ready-made notifiers

def _check_url(url: str) -> None:
    """Alerts go over https. Plain http is only allowed for a local test server."""
    parsed = urlparse(url)
    local = parsed.hostname in ("localhost", "127.0.0.1")
    if parsed.scheme != "https" and not (parsed.scheme == "http" and local):
        raise ValueError(f"alert URL must start with https:// (got {url!r})")


def _post_json(url: str, body: bytes, headers: dict, timeout: float) -> None:
    request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(request, timeout=timeout):
        pass


def sign_body(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, sha256).hexdigest()


def verify_signature(body: bytes, header_value: str, secret: str) -> bool:
    """For the RECEIVER of a signed webhook: True if the body is exactly what was sent."""
    return hmac.compare_digest(sign_body(body, secret), header_value)


def webhook(url: str, secret: Optional[str] = None, timeout: float = 5) -> Callable:
    """POST the alert as JSON. With a secret, the body is HMAC-SHA256 signed in X-Loop-Guard-Signature."""
    _check_url(url)

    def notify(alert: dict) -> None:
        body = json.dumps(alert, default=str).encode()
        headers = {SIGNATURE_HEADER: sign_body(body, secret)} if secret else {}
        _post_json(url, body, headers, timeout)
    return notify


def slack(webhook_url: str, timeout: float = 5) -> Callable:
    """Post to a Slack incoming-webhook URL."""
    _check_url(webhook_url)

    def notify(alert: dict) -> None:
        text = f"Loop Guard: {alert['summary']} (agent {alert['metadata']['agent_id']})"
        _post_json(webhook_url, json.dumps({"text": text}).encode(), {}, timeout)
    return notify


def pagerduty(routing_key: str, url: str = PAGERDUTY_EVENTS_URL, timeout: float = 5) -> Callable:
    """Trigger a PagerDuty incident (Events API v2). `url` is only changed in tests."""
    _check_url(url)

    def notify(alert: dict) -> None:
        payload = {
            "routing_key": routing_key,
            "event_action": "trigger",
            "payload": {
                "summary": alert["summary"],
                "source": f"loop-guard:{alert['metadata']['agent_id']}",
                "severity": "error" if alert["severity"] == "needs_action" else "info",
                "custom_details": alert["metadata"],
            },
        }
        _post_json(url, json.dumps(payload, default=str).encode(), {}, timeout)
    return notify


def email(host: str, sender: str, recipients: "list[str]", port: int = 587,
          username: Optional[str] = None, password: Optional[str] = None,
          use_tls: bool = True, timeout: float = 10) -> Callable:
    """Send a plain-text email through your own SMTP server."""
    def notify(alert: dict) -> None:
        message = EmailMessage()
        message["Subject"] = f"Loop Guard: {alert['summary']}"
        message["From"] = sender
        message["To"] = ", ".join(recipients)
        message.set_content(json.dumps(alert, indent=2, default=str))
        with smtplib.SMTP(host, port, timeout=timeout) as server:
            if use_tls:
                server.starttls()
            if username:
                server.login(username, password or "")
            server.send_message(message)
    return notify
