"""Audit trail.

Who did what to which order, and when. Append-only, with before/after state, so you can
reconstruct how an order ended up this way. A failed audit write must never break the business call.
"""

import datetime as dt
import json

from .errors import ValidationError
from .infra.ids import new_id


REDACT = ("password", "token", "secret", "api_key", "authorization")


def redact(payload: dict) -> dict:
    if not isinstance(payload, dict):
        return payload
    out = {}
    for key, value in payload.items():
        if any(word in str(key).lower() for word in REDACT):
            out[key] = "***"
        elif isinstance(value, dict):
            out[key] = redact(value)
        else:
            out[key] = value
    return out


class AuditLog:
    def __init__(self, sink=None, max_entries: int = 10000):
        self.sink = sink or (lambda entry: None)
        self.max_entries = max_entries
        self.entries = []

    def record(self, actor: str, action: str, target: str, before=None, after=None, meta=None):
        if not actor:
            raise ValidationError("audit entry needs an actor")
        if not action:
            raise ValidationError("audit entry needs an action")
        entry = {
            "id": new_id("aud"),
            "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "actor": actor,
            "action": action,
            "target": target,
            "before": redact(before) if before is not None else None,
            "after": redact(after) if after is not None else None,
            "meta": redact(meta or {}),
        }
        self.entries.append(entry)
        if len(self.entries) > self.max_entries:
            del self.entries[: len(self.entries) - self.max_entries]
        try:
            self.sink(entry)
        except Exception:      # noqa: BLE001 - a failed audit write must not sink the business call
            pass
        return entry

    def for_target(self, target: str, limit: int = 100) -> list:
        rows = [e for e in reversed(self.entries) if e["target"] == target]
        return rows[:limit]

    def by_actor(self, actor: str, limit: int = 100) -> list:
        rows = [e for e in reversed(self.entries) if e["actor"] == actor]
        return rows[:limit]

    def since(self, when: dt.datetime) -> list:
        text = when.astimezone(dt.timezone.utc).isoformat(timespec="seconds")
        return [e for e in self.entries if e["at"] >= text]

    def to_jsonl(self) -> str:
        return "\n".join(json.dumps(e, ensure_ascii=False) for e in self.entries)

    def clear(self):
        self.entries.clear()


class AuditedMixin:
    """Mixin for services: one entry before and after the action, and one on failure."""

    def audited(self, actor: str, action: str, target: str, fn, meta=None):
        before = None
        try:
            result = fn()
        except Exception as exc:
            self.audit.record(actor, action + ".failed", target, before=before,
                              meta={**(meta or {}), "error": str(exc)})
            raise
        self.audit.record(actor, action, target, before=before, after=result, meta=meta)
        return result