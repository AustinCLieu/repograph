"""Provider-neutral errors for Ask's LLM call."""


class LLMNotConfiguredError(Exception):
    """No API key is configured for the selected provider, so Ask is unavailable."""

    def __init__(self, message: str = "Ask is not configured on this server."):
        super().__init__(message)
        self.message = message


class LLMError(Exception):
    """A provider failure with a user-facing message and the HTTP status our API should return."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
