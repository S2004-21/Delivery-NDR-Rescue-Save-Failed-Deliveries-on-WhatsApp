"""Structured logging with PII and API key redaction."""

import logging
import re

_REDACTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Anthropic & common API keys
    (re.compile(r"sk-ant-[A-Za-z0-9_\-]+"), "[REDACTED_API_KEY]"),
    (re.compile(r"Bearer\s+[A-Za-z0-9._\-]{8,}", re.IGNORECASE), "Bearer [REDACTED]"),
    (
        re.compile(
            r'(["\']?(?:tms_api_key|api_key|authorization|x-api-key|password|secret)["\']?\s*[:=]\s*["\']?)([^"\'\s,}]+)',
            re.IGNORECASE,
        ),
        r"\1[REDACTED]",
    ),
    # Email addresses
    (re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
    # Indian phone numbers (+91 / 10-digit)
    (re.compile(r"(?:\+?91[\s\-]?)?[6-9]\d{9}\b"), "[REDACTED_PHONE]"),
    # Generic 10-13 digit phone-like sequences
    (re.compile(r"\b\d{10,13}\b"), "[REDACTED_NUM]"),
    # Indian pincodes (6 digits starting 1-9)
    (re.compile(r"\b[1-9]\d{5}\b"), "[REDACTED_PIN]"),
]


def redact_sensitive(text: str) -> str:
    """Redact API keys, secrets, emails, phone numbers, and pincodes from a string."""
    if not text:
        return text
    result = text
    for pattern, replacement in _REDACTION_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


class RedactingFilter(logging.Filter):
    """Logging filter that scrubs PII and secrets from log messages and args."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
        except Exception:
            rendered = str(record.msg)
        record.msg = redact_sensitive(rendered)
        record.args = ()
        return True


def configure_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    redactor = RedactingFilter()
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )
        root.addHandler(handler)
    for handler in root.handlers:
        if not any(isinstance(f, RedactingFilter) for f in handler.filters):
            handler.addFilter(redactor)
    # Prevent verbose httpx logs from printing headers/URLs with tokens
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
