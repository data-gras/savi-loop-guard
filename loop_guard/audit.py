"""
loop_guard/audit.py - an append-only JSON-lines record of what the guard flagged and who changed its settings.

Give it a secret and every line carries an HMAC signature, so a line that was edited
afterwards no longer verifies. Writing never raises: a full disk must not stop an agent.
"""
import hmac
import json
import logging
import threading
from datetime import datetime, timezone
from hashlib import sha256
from typing import Optional

logger = logging.getLogger("loop_guard")


def _sign(record: dict, secret: str) -> str:
    body = json.dumps(record, sort_keys=True, default=str)
    return hmac.new(secret.encode(), body.encode(), sha256).hexdigest()


def verify_line(line: str, secret: str) -> bool:
    """True if this audit line is untouched since it was written."""
    record = json.loads(line)
    claimed = record.pop("sig", None)
    return claimed is not None and hmac.compare_digest(claimed, _sign(record, secret))


class AuditLog:
    def __init__(self, path: Optional[str] = None, secret: Optional[str] = None) -> None:
        self.path = path
        self.secret = secret
        self._lock = threading.Lock()

    def write(self, kind: str, **fields) -> None:
        """Append one record. Does nothing when no path was given."""
        if not self.path:
            return
        record = {"time": datetime.now(timezone.utc).isoformat(), "kind": kind, **fields}
        if self.secret:
            record["sig"] = _sign(record, self.secret)
        try:
            with self._lock, open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, default=str) + "\n")
        except Exception:
            logger.warning("loop-guard could not write to its audit log (%s)", self.path, exc_info=True)
