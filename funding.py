"""Shared deterministic rendering for a single retrieved funding record."""
import re

_SYNTHESIS = re.compile(
    r"\b(?:calculat\w*|comput\w*|compar\w*|estimat\w*|interpret\w*|"
    r"explain|why|breakdown|work out|how does|what if|how much (?:can|will) I)\b",
    re.I,
)


def funding_answer(question, record):
    """Return the complete source wording, or None when interpretation is needed."""
    value = record.get("funding")
    if not isinstance(value, str) or not value.strip():
        return None
    scheme = record["scheme"]
    request = question.casefold().replace(scheme.casefold(), "")
    if _SYNTHESIS.search(request):
        return None
    return format_funding(scheme, value)


def format_funding(scheme, value):
    return f"**{scheme}**\n\n**Funding details:** {value.strip()}"
