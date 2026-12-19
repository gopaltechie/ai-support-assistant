"""Typed domain errors. The HTTP edge maps these to RFC 7807 problem responses."""

from __future__ import annotations


class DomainError(Exception):
    """Base class. `code` is a stable machine-readable identifier."""

    code: str = "domain_error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code


class ValidationFailed(DomainError):
    code = "validation_failed"


class NotFound(DomainError):
    code = "not_found"


class AuthenticationFailed(DomainError):
    code = "authentication_failed"


class AccountLocked(DomainError):
    code = "account_locked"


class PermissionDenied(DomainError):
    code = "permission_denied"


class Conflict(DomainError):
    code = "conflict"


class RateLimited(DomainError):
    code = "rate_limited"


class UnsupportedDocument(DomainError):
    code = "unsupported_document"


class UpstreamUnavailable(DomainError):
    """A dependency (LLM, CRM, ...) failed or timed out."""

    code = "upstream_unavailable"
