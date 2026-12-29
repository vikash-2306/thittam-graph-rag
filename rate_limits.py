"""Sanitized Groq quota diagnostics shared by SSE and evaluation."""
import re

QUOTAS = {"RPM", "TPM", "RPD", "TPD"}


def quota_kind(error):
    """Return only a known dimension. A delay or reset time alone is ambiguous."""
    kind = getattr(error, "quota", None)
    if kind in QUOTAS:
        return kind
    # Never return or log the provider message, credentials or account identifiers.
    body = getattr(error, "body", None)
    message = str(body if body else error)
    names = set(re.findall(r"\b(?:RPM|TPM|RPD|TPD)\b", message.upper()))
    for resource, period in re.findall(
            r"\b(requests?|tokens?)[\s_-]+per[\s_-]+(minute|day)\b", message.lower()):
        names.add(resource[0].upper() + "P" + period[0].upper())
    return names.pop() if len(names) == 1 else "unknown"
