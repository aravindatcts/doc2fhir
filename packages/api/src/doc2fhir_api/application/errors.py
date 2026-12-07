"""Application-level errors mapped to HTTP responses by the presentation layer."""

from __future__ import annotations


class ApplicationError(Exception):
    """Base error raised by application use cases."""


class NotFoundError(ApplicationError):
    """Requested resource or artifact does not exist."""


class ConflictError(ApplicationError):
    """State transition or concurrent operation conflict."""


class ValidationFailedError(ApplicationError):
    """Client supplied invalid input."""


class PayloadTooLargeError(ApplicationError):
    """Uploaded payload exceeds configured size limit."""


class RunUnavailableError(ApplicationError):
    """The local extraction queue cannot accept work."""
