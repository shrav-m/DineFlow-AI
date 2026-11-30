"""Domain errors translated by API and UI layers."""


class ValidationError(ValueError):
    """Raised when supplied data violates a business rule."""


class NotFoundError(LookupError):
    """Raised when a requested record does not exist."""


class ConfirmationRequiredError(ValidationError):
    """Raised when an order is submitted without explicit confirmation."""
