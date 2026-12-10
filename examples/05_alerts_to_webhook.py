"""
05 - Get told when it happens: a signed webhook, received by a tiny local server.

    python examples/05_alerts_to_webhook.py

Nothing leaves your machine: the "receiver" is a few lines of standard-library code on
localhost. In real use the URL is your own service (https only), or use alerts.slack(...),
alerts.pagerduty(...) or alerts.email(...) instead.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from loop_guard import LoopDetected, LoopGuard, alerts

SECRET = "example-shared-secret"
delivered = threading.Event()
received = {}


class Receiver(BaseHTTPRequestHandler):
    """What YOUR service would do: check the signature first, only then trust the body."""

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        signature = self.headers.get(alerts.SIGNATURE_HEADER, "")
        received["signature_ok"] = alerts.verify_signature(body, signature, SECRET)
        received["alert"] = json.loads(body)
        self.send_response(200)
        self.end_headers()
        delivered.set()

    def log_message(self, *args):            # keep the example's output tidy
        pass


server = HTTPServer(("127.0.0.1", 0), Receiver)
threading.Thread(target=server.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{server.server_port}/hook"      # plain http is allowed for localhost only

guard = LoopGuard(mode="enforce", notifiers=[alerts.webhook(url, secret=SECRET)])


@guard.protect(agent_id="support-bot")
def search_web(query):
    return query


for _ in range(10):
    try:
        search_web("refund policy order 88123")
    except LoopDetected:
        break                                  # the alert is sent in the background; the agent is not slowed

if delivered.wait(timeout=5):
    alert = received["alert"]
    print(f"signature valid: {received['signature_ok']}")
    print(f"severity:        {alert['severity']}")
    print(f"summary:         {alert['summary']}")
    print(f"rule:            {alert['metadata']['rule']}")
else:
    print("no alert arrived within 5 seconds")
server.shutdown()
