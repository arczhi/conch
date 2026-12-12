"""Domain exceptions. All inherit MeridianError; the web layer maps them to status codes."""


class MeridianError(Exception):
    """Base class for every business error."""

    status = 500
    code = "internal_error"

    def __init__(self, message: str = "", **ctx):
        super().__init__(message or self.code)
        self.message = message or self.code
        self.ctx = ctx

    def to_dict(self) -> dict:
        return {"error": {"code": self.code, "message": self.message, **self.ctx}}


class ValidationError(MeridianError):
    status = 400
    code = "validation_error"


class NotFound(MeridianError):
    status = 404
    code = "not_found"


class Conflict(MeridianError):
    status = 409
    code = "conflict"


class Unauthorized(MeridianError):
    status = 401
    code = "unauthorized"


class Forbidden(MeridianError):
    status = 403
    code = "forbidden"


class RateLimited(MeridianError):
    status = 429
    code = "rate_limited"


class InsufficientStock(Conflict):
    code = "insufficient_stock"


class InvalidTransition(Conflict):
    code = "invalid_transition"


class CurrencyMismatch(ValidationError):
    code = "currency_mismatch"


class ExceededRefund(Conflict):
    code = "exceeded_refund"


class DuplicateRequest(Conflict):
    code = "duplicate_request"