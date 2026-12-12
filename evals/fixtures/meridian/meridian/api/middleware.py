"""Middleware.

All plain generator functions: give a config, get back a (req, route) -> None callable.
Middleware only allows, rejects, or fills in context; it never builds a body - the router does.
"""

import time
import uuid

from ..errors import Forbidden, Unauthorized, ValidationError
from ..infra.ids import new_id

MAX_BODY_BYTES = 1 << 20


def request_id(req, route):
    req.request_id = req.headers.get("x-request-id") or new_id("req")
    return None


def body_limit(limit: int = MAX_BODY_BYTES):
    def mw(req, route):
        body = req.body
        size = len(body) if isinstance(body, (str, bytes)) else len(str(body))
        if size > limit:
            raise ValidationError(f"request body too large: {size} > {limit}")

    return mw


def timing(sink=None):
    def mw(req, route):
        req.started = time.monotonic()
        if sink:
            sink({"request_id": getattr(req, "request_id", ""), "path": req.path, "method": req.method})

    return mw


class Auth:
    """Minimal auth: token -> roles. Production would use OIDC; this is enough for tests."""

    def __init__(self, tokens=None):
        self.tokens = tokens or {}
        self.sessions = {}

    def issue(self, actor: str, roles=("cashier",), token: str = None) -> str:
        token = token or uuid.uuid4().hex
        self.tokens[token] = {"actor": actor, "roles": set(roles)}
        self.sessions[token] = time.time()
        return token

    def revoke(self, token: str) -> bool:
        self.tokens.pop(token, None)
        return self.sessions.pop(token, None) is not None

    def resolve(self, req):
        token = req.headers.get("authorization", "").replace("Bearer ", "").strip()
        if not token:
            raise Unauthorized("missing token")
        info = self.tokens.get(token)
        if info is None:
            raise Unauthorized("invalid token")
        req.actor = info["actor"]
        req.roles = info["roles"]
        return info

    def middleware(self):
        def mw(req, route):
            self.resolve(req)

        return mw

    def require_role(self, *roles):
        def mw(req, route):
            info = self.tokens.get(
                req.headers.get("authorization", "").replace("Bearer ", "").strip()
            )
            if info is None:
                raise Unauthorized("invalid token")
            if not set(roles) & info["roles"]:
                raise Forbidden(f"需要角色 {roles}", actor=info["actor"])

        return mw


def audit_trail(audit, action: str):
    """Write successful calls into the audit log."""

    def mw(req, route):
        target = req.path
        audit.record(getattr(req, "actor", "") or "anonymous", action, target,
                     meta={"method": req.method, "query": dict(req.query)})

    return mw


def compose(*middlewares):
    """Run in order; the first exception aborts the chain."""

    def mw(req, route):
        for m in middlewares:
            m(req, route)

    return mw


DEFAULTS = (request_id, body_limit())