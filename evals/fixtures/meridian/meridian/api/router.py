"""A minimal router.

No framework: one dict from (method, path) to handler, with :name placeholders in the path.
Handlers all look like handler(ctx, **params) -> dict or (dict, status).

Error translation lives here; business code only raises domain exceptions.
"""

import json
import re
import time
import traceback

from ..errors import MeridianError, NotFound, ValidationError


class Request:
    def __init__(self, method: str, path: str, body=None, query=None, headers=None, actor: str = ""):
        self.method = method.upper()
        self.path = path
        self.body = body or {}
        self.query = query or {}
        self.headers = headers or {}
        self.actor = actor

    def json(self) -> dict:
        if isinstance(self.body, dict):
            return self.body
        if not self.body:
            return {}
        try:
            data = json.loads(self.body)
        except Exception as exc:
            raise ValidationError("请求体不是合法 JSON") from exc
        if not isinstance(data, dict):
            raise ValidationError("请求体必须是对象")
        return data


class Response:
    def __init__(self, body=None, status: int = 200, headers=None):
        self.body = body if body is not None else {}
        self.status = status
        self.headers = headers or {"content-type": "application/json"}

    def to_json(self) -> str:
        return json.dumps(self.body, ensure_ascii=False, default=str)

    def __repr__(self):
        return f"<Response {self.status}>"


class Router:
    def __init__(self, middleware=(), logger=None, debug: bool = False):
        self.routes = []
        self.middleware = list(middleware)
        self.logger = logger
        self.debug = debug
        self.stats = {"hits": 0, "errors": 0, "seconds": 0.0}

    # ---------- registration ----------

    def add(self, method: str, pattern: str, handler, name: str = ""):
        regex = re.compile("^" + re.sub(r":(\w+)", r"(?P<\1>[^/]+)", pattern) + "$")
        self.routes.append({"method": method.upper(), "pattern": pattern,
                            "regex": regex, "handler": handler,
                            "name": name or handler.__name__})
        return self

    def get(self, pattern, handler):
        return self.add("GET", pattern, handler)

    def post(self, pattern, handler):
        return self.add("POST", pattern, handler)

    def put(self, pattern, handler):
        return self.add("PUT", pattern, handler)

    def delete(self, pattern, handler):
        return self.add("DELETE", pattern, handler)

    def names(self) -> list:
        return [f"{r['method']} {r['pattern']}" for r in self.routes]

    # ---------- matching ----------

    def match(self, method: str, path: str):
        path = path.split("?", 1)[0]
        allowed = []
        for route in self.routes:
            m = route["regex"].match(path)
            if not m:
                continue
            if route["method"] != method.upper():
                allowed.append(route["method"])
                continue
            return route, m.groupdict(), []
        return None, None, allowed

    # ---------- dispatch ----------

    def handle(self, req: Request) -> Response:
        started = time.monotonic()
        self.stats["hits"] += 1
        try:
            route, params, allowed = self.match(req.method, req.path)
            if route is None:
                if allowed:
                    raise MeridianError(f"方法不允许,可用: {', '.join(allowed)}")
                raise NotFound(f"没有这个接口: {req.path}")
            for mw in self.middleware:
                mw(req, route)
            result = route["handler"](req, **(params or {}))
            return self._wrap(result)
        except MeridianError as exc:
            self.stats["errors"] += 1
            return Response(exc.to_dict(), exc.status)
        except Exception as exc:      # noqa: BLE001  - last resort; never leak a stack to the client
            self.stats["errors"] += 1
            if self.logger:
                self.logger(f"unhandled: {exc}\n{traceback.format_exc()}")
            body = {"error": {"code": "internal_error", "message": "服务器内部错误"}}
            if self.debug:
                body["error"]["detail"] = str(exc)
            return Response(body, 500)
        finally:
            self.stats["seconds"] += time.monotonic() - started

    @staticmethod
    def _wrap(result) -> Response:
        if isinstance(result, Response):
            return result
        if isinstance(result, tuple) and len(result) == 2 and isinstance(result[1], int):
            return Response(result[0], result[1])
        return Response(result)

    # ---------- middleware ----------

    def require(self, actor: str, roles):
        """Build a middleware that requires the actor to hold one of the given roles."""
        from ..errors import Forbidden

        def mw(req, route):
            if actor not in getattr(req, "roles", {}).get(req.actor, set()):
                raise Forbidden(f"{req.actor} 无权访问 {route['pattern']}")

        return mw

    def rate_limit(self, limiter, per_route: bool = True):
        def mw(req, route):
            key = f"{req.actor}:{route['pattern']}" if per_route else req.actor
            limiter.acquire(key)

        return mw


def make_request(method: str, path: str, body=None, query=None, actor: str = "") -> Request:
    return Request(method, path, body or {}, query or {}, actor=actor)