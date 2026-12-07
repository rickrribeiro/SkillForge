"""AI failure taxonomy.

Each failure has a ``kind`` that drives retries (``recoverable``) and the
message shown to the learner. Error details never include credentials.
"""

from django.db import models

from ai.redact import redact


class FailureKind(models.TextChoices):
    NOT_CONNECTED = "not_connected", "AI is not connected"
    SIMULATED_OUTAGE = "simulated_outage", "Simulated outage (demo switch)"
    UNAVAILABLE = "unavailable", "AI service unavailable"
    TIMEOUT = "timeout", "AI call timed out"
    RATE_LIMITED = "rate_limited", "Rate limited"
    USAGE_LIMIT = "usage_limit", "ChatGPT plan usage limit reached"
    AUTH = "auth", "Authentication rejected"
    NOT_ELIGIBLE = "not_eligible", "Account not eligible"
    INCOMPLETE = "incomplete", "Incomplete response"
    CONTRACT = "contract", "Response did not match the contract"
    SEMANTIC = "semantic", "Response failed validation"
    UNSUPPORTED = "unsupported", "Request not supported"


RECOVERABLE = {
    FailureKind.UNAVAILABLE,
    FailureKind.TIMEOUT,
    FailureKind.RATE_LIMITED,
    FailureKind.INCOMPLETE,
    FailureKind.CONTRACT,
    FailureKind.SEMANTIC,
}

USER_MESSAGES = {
    FailureKind.NOT_CONNECTED: "Connect your ChatGPT account in Settings to use AI features.",
    FailureKind.SIMULATED_OUTAGE: "The AI outage switch is on (Settings). No model was called.",
    FailureKind.UNAVAILABLE: "The AI service is unavailable right now.",
    FailureKind.TIMEOUT: "The AI took too long to answer.",
    FailureKind.RATE_LIMITED: "The AI service is rate limiting requests. Try again in a minute.",
    FailureKind.USAGE_LIMIT: "Your ChatGPT plan usage limit was reached. See chatgpt.com/settings/usage.",
    FailureKind.AUTH: "The ChatGPT connection was rejected. Reconnect in Settings.",
    FailureKind.NOT_ELIGIBLE: "This ChatGPT account cannot use its plan in other apps.",
    FailureKind.INCOMPLETE: "The AI answer was cut off.",
    FailureKind.CONTRACT: "The AI answer was not in the expected format.",
    FailureKind.SEMANTIC: "The AI answer referenced things that do not exist or broke the plan rules.",
    FailureKind.UNSUPPORTED: "The request used a feature the connected plan does not support.",
}


class AIError(Exception):
    def __init__(self, kind: FailureKind, detail: str = ""):
        self.kind = FailureKind(kind)
        self.detail = redact(detail)[:500]
        super().__init__(f"{self.kind}: {self.detail}")

    @property
    def recoverable(self) -> bool:
        return self.kind in RECOVERABLE

    @property
    def user_message(self) -> str:
        return USER_MESSAGES[self.kind]


class ValidationFailed(Exception):
    """Raised by task validators when an AI proposal breaks a deterministic rule."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems))
