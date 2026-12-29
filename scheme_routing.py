"""Conservative, source-backed shortcuts shared by both response paths."""
import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data" / "clean_schemes.json"
PATTERNS = {
    "eligibility": r"who is eligible for|what are the eligibility criteria for",
    "funding": r"what is the subsidy for|what is the funding for",
    "application": r"how to apply for|how do i apply for",
    "scheme_details": r"explain|describe|tell me about|what is",
}


def key(value):
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


@lru_cache(maxsize=1)
def _index(modified):
    index = {}
    for row in json.loads(DATA.read_text(encoding="utf-8")):
        name = key(row["scheme_name"])
        index[name] = None if name in index else row
    return index


def match(question):
    text = key(question).rstrip("?.!").strip()
    index = _index(DATA.stat().st_mtime_ns)
    for intent, pattern in PATTERNS.items():
        found = re.fullmatch(r"(?:" + pattern + r") (.+)", text)
        if found and (row := index.get(found[1])):
            return intent, row
    if row := index.get(text):
        return "scheme_details", row
    return None, None


def find_exact_scheme(question):
    intent, row = match(question)
    return row.copy() if intent == "scheme_details" else None


def local_intent(question):
    intent, row = match(question)
    if row:
        return {"intent": intent, "entity": row["scheme_name"]}


def record_answer(question, intent, record):
    route, row = match(question)
    if not row or route != intent:
        return None
    return format_record(row, intent, record)


def format_record(row, intent, record):
    from guardrails import official_scheme_id

    if not row or row["scheme_name"] != record.get("scheme"):
        return None
    if official_scheme_id(record.get("source")) != "Scheme:" + row["scheme_id"]:
        return None
    field = "description" if intent == "eligibility" else "application"
    value = record.get(field)
    if not isinstance(value, str) or key(value) in {"", "n/a", "none", "unknown", "not available"}:
        return None
    if value.rstrip().endswith(("...", "\u2026", ":", ",")):
        return None
    if intent == "eligibility":
        # Never discard a graph condition that the full description does not cover.
        if not record.get("eligible_groups") or key(value) != key(row.get("description") or ""):
            return None
        if not re.search(r"\b(?:ell?igible|will be trained|distributed to)\b", key(value)):
            return None
        for field in ("eligible_groups", "preferred_groups", "eligibility"):
            items = record.get(field)
            if not isinstance(items, list) or any(
                not isinstance(item, str) or not key(item)
                or not re.search(r"(?<!\w)" + re.escape(key(item)) + r"(?!\w)", key(value))
                for item in items
            ):
                return None
    elif intent != "application":
        return None
    answer = f"**{record['scheme']}**\n\n{value.strip()}"
    if intent == "eligibility" and record["preferred_groups"] and not re.search(
            r"\b(?:preference|preferred|priority)\b", key(value)):
        answer += "\n\n**Preferred groups:** " + ", ".join(record["preferred_groups"])
    return answer
