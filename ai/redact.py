"""Remove credentials from text before it reaches a log line or a stored failure detail.

The OAuth callback URL carries a one-time ``code`` and ``state`` in its query string, and
HTTP access logs (``runserver``) print the full request line. Tokens should never be logged
at all; this is the safety net for when a URL, header or error message slips through.
"""

import logging
import re

SENSITIVE_PARAMS = r"code|state|token|access_token|refresh_token|id_token|code_verifier|client_secret|password|sessionid|csrfmiddlewaretoken"
_PARAM = re.compile(rf"([?&;](?:{SENSITIVE_PARAMS})=)[^&\s\"']*", re.I)
_BEARER = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.I)
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*")
_JSON_SECRET = re.compile(r"""(["']?(?:access_token|refresh_token|id_token|client_secret)["']?\s*[:=]\s*["']?)[^"'\s,}]+""", re.I)

REDACTED = "[redacted]"


def redact(text: str) -> str:
    text = _PARAM.sub(rf"\1{REDACTED}", text)
    text = _BEARER.sub(rf"\1{REDACTED}", text)
    text = _JWT.sub(REDACTED, text)
    return _JSON_SECRET.sub(rf"\1{REDACTED}", text)


class RedactFilter(logging.Filter):
    """Logging filter: renders the message once, redacted, and drops the raw arguments."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # a malformed log call must not break logging
            return True
        clean = redact(message)
        if clean != message or record.args:
            record.msg, record.args = clean, ()
        return True
