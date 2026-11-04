"""The transports' shared error type."""


class ForgeError(RuntimeError):
    """A forge refused or failed a request in a way the user fixes (rate limit,
    auth, server error, an over-large search). The runner reports it in one line;
    any other exception is a bug and keeps its traceback."""
