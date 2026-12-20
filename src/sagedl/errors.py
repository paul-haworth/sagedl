"""Exceptions raised by sagedl."""


class SageError(Exception):
    """Base class for expected, user-facing errors."""


class ConfigError(SageError):
    """Configuration is missing or invalid."""


class CaptureError(SageError):
    """A browser capture (HAR) could not be parsed."""


class AuthError(SageError):
    """Login failed or credentials are missing."""


class SessionExpired(SageError):
    """The Sage HR session is missing, expired, or was rejected."""


class CloudflareError(SageError):
    """Cloudflare presented a browser challenge instead of the API response."""


class ApiError(SageError):
    """The Sage HR API returned an unexpected response."""


class NamingError(SageError):
    """A filename could not be produced from the document metadata."""
