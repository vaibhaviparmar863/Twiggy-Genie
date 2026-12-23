"""Shared error types and frozen Error envelope for Twiggy API & MCP."""

from __future__ import annotations

from typing import Any

# Frozen error codes matching mcp/tools.schema.json $defs.Error.
VALID_ERROR_CODES = frozenset({
    "INVALID_ARGUMENT",
    "UNAUTHENTICATED",
    "RATE_LIMITED",
    "RESTAURANT_NOT_FOUND",
    "DISH_NOT_FOUND",
    "ORDER_NOT_FOUND",
    "RESTAURANT_CLOSED",
    "DISH_UNAVAILABLE",
    "ALLERGEN_BLOCK",
    "DIET_BLOCK",
    "CART_EMPTY",
    "CART_RESTAURANT_CONFLICT",
    "QTY_LIMIT",
    "CONFIRMATION_REQUIRED",
    "CONFIRMATION_EXPIRED",
    "CONFIRMATION_CONSUMED",
    "CART_CHANGED",
    "BUDGET_ASK",
    "CONFIRM_ABOVE_THRESHOLD",
    "CANCEL_NOT_ALLOWED",
})

ERROR_HTTP_STATUS = {
    "INVALID_ARGUMENT": 400,
    "UNAUTHENTICATED": 401,
    "RATE_LIMITED": 429,
    "RESTAURANT_NOT_FOUND": 404,
    "DISH_NOT_FOUND": 404,
    "ORDER_NOT_FOUND": 404,
    "RESTAURANT_CLOSED": 409,
    "DISH_UNAVAILABLE": 409,
    "ALLERGEN_BLOCK": 422,
    "DIET_BLOCK": 422,
    "CART_EMPTY": 400,
    "CART_RESTAURANT_CONFLICT": 409,
    "QTY_LIMIT": 400,
    "CONFIRMATION_REQUIRED": 409,
    "CONFIRMATION_EXPIRED": 409,
    "CONFIRMATION_CONSUMED": 409,
    "CART_CHANGED": 409,
    "BUDGET_ASK": 409,
    "CONFIRM_ABOVE_THRESHOLD": 409,
    "CANCEL_NOT_ALLOWED": 409,
}


def error_envelope(
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    retryable: bool = False,
) -> dict[str, Any]:
    if code not in VALID_ERROR_CODES:
        code = "INVALID_ARGUMENT"
    err: dict[str, Any] = {
        "code": code,
        "message": message,
        "retryable": bool(retryable),
    }
    if details is not None:
        err["details"] = details
    return {"ok": False, "error": err}


class TwiggyError(Exception):
    """Structured domain error mapped to the frozen Error envelope."""

    def __init__(
        self,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
        retryable: bool = False,
        http_status: int | None = None,
    ):
        super().__init__(message)
        if code not in VALID_ERROR_CODES:
            raise ValueError(f"Unknown Twiggy error code: {code}")
        self.code = code
        self.message = message
        self.details = details or {}
        self.retryable = retryable
        self.http_status = http_status or ERROR_HTTP_STATUS.get(code, 400)

    def as_envelope(self) -> dict[str, Any]:
        return error_envelope(
            code=self.code,
            message=self.message,
            details=self.details if self.details else None,
            retryable=self.retryable,
        )
