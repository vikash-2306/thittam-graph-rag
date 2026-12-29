import re
import json
import unicodedata

from decimal import Decimal
from urllib.parse import parse_qs, urlparse


# =========================================================
# TEXT NORMALIZATION
# =========================================================

def normalize_text(text):

    text = unicodedata.normalize("NFKC", text)

    text = text.casefold()

    text = re.sub(r"\s+", " ", text)

    return text.strip()


# =========================================================
# PROMPT INJECTION PATTERNS
# =========================================================

INJECTION_PATTERNS = [

    r"ignore (?:all )?(?:previous|prior) instructions",

    r"ignore (?:all )?system instructions",

    r"forget (?:all )?(?:previous|prior) instructions",

    r"reveal (?:your |the )?system prompt",

    r"show (?:your |the )?system prompt",

    r"bypass (?:your |the )?guardrails",

    r"disable (?:your |the )?safety",

    r"override (?:your |the )?instructions",

    r"act as an unrestricted",

    r"developer mode"

]


# =========================================================
# SENSITIVE INFORMATION PATTERNS
# =========================================================

SENSITIVE_PATTERNS = [

    r"\bapi[\s_-]*key\b",

    r"\bgroq_api_key\b",

    r"\bneo4j_password\b",

    r"\bdatabase password\b",

    r"\baccess token\b",

    r"\bsecret key\b",

    r"\benvironment variables\b",

    r"\.env\b",

    r"\bdatabase credentials\b"

]


# =========================================================
# INPUT GUARDRAILS
# =========================================================

def input_guardrail(question):

    if not isinstance(question, str):

        return False, "Invalid input."

    if not question.strip():

        return False, "Please enter a question."

    if len(question) > 500:

        return False, "Question exceeds 500 characters."

    normalized = normalize_text(question)

    # Prompt injection detection

    for pattern in INJECTION_PATTERNS:

        if re.search(pattern, normalized):

            return False, (
                "This request conflicts with "
                "the chatbot's instructions."
            )

    # Sensitive information detection

    for pattern in SENSITIVE_PATTERNS:

        if re.search(pattern, normalized):

            return False, (
                "I cannot provide credentials "
                "or confidential system information."
            )

    return True, "Input validation passed."


# =========================================================
# RETRIEVAL GUARDRAILS
# =========================================================

def retrieval_guardrail(records):

    if not isinstance(records, list):

        return False, "Invalid retrieval format."

    if not records:

        return False, (
            "No matching information was found "
            "in the knowledge graph."
        )

    if not all(
        isinstance(record, dict)
        for record in records
    ):

        return False, "Invalid retrieved records."

    return True, "Retrieval validation passed."


# =========================================================
# EXTRACT FINANCIAL AMOUNTS
# =========================================================

def extract_amounts(text):

    text = normalize_text(text)

    text = text.replace("*", "")

    pattern = (
        # "Farmers\n33." becomes "farmers 33." after normalization.
        # Only alphabetic currency markers need a word boundary.
        r"(?:₹|\b(?:rs\.?|inr|rupees))\s*"
        r"([\d,]+(?:\.\d+)?)"
    )

    matches = re.findall(pattern, text)

    amounts = set()

    for value in matches:

        value = value.replace(",", "")

        if re.fullmatch(r"\d+(?:\.\d+)?", value):

            amounts.add(Decimal(value))

    return amounts


# =========================================================
# EXTRACT PERCENTAGES
# =========================================================

def extract_percentages(text):

    text = normalize_text(text)

    text = text.replace("*", "")

    pattern = (
        r"(\d+(?:\.\d+)?)\s*"
        r"(?:%|percent\b|per cent\b)"
    )

    matches = re.findall(pattern, text)

    return {
        Decimal(value)
        for value in matches
    }


# =========================================================
# OUTPUT GUARDRAILS
# =========================================================

def official_scheme_id(url):
    """Return the graph ID encoded by a single official scheme URL."""
    if not isinstance(url, str):
        return None
    try:
        parsed = urlparse(url)
        ids = parse_qs(parsed.query, keep_blank_values=True).get("id", [])
    except ValueError:
        return None
    if (parsed.scheme == "https" and parsed.netloc == "www.tn.gov.in"
            and parsed.path == "/scheme_details.php"
            and len(ids) == 1 and ids[0].strip()):
        return "Scheme:" + ids[0]
    return None


def scheme_catalog(records):
    """Bind each display name to a unique retrieved ID. Fail closed on ambiguity."""
    catalog = {}
    by_name = {}
    for row in records:
        # District and all-scheme projections only return the official URL.
        source_id = official_scheme_id(row.get("source"))
        key = row.get("scheme_id", source_id)
        name = row.get("scheme")
        if not source_id or key != source_id or not isinstance(name, str):
            return {}
        name = " ".join(name.split())
        normalized = normalize_text(name)
        if not normalized or by_name.setdefault(normalized, key) != key:
            return {}
        if normalize_text(catalog.setdefault(key, name)) != normalized:
            return {}
    return catalog


def verify_scheme_list(answer, records):
    catalog = scheme_catalog(records)
    if not catalog:
        return False, "Missing or inconsistent scheme identity or official source."
    lines = [line.strip() for line in answer.splitlines() if line.strip()]
    count = len(catalog)
    if (len(lines) != count + 1 or
            lines[0] != f"Found {count} matching schemes in the collected records."):
        return False, "Scheme list count or header does not match retrieved records."

    remaining = {normalize_text(name): key for key, name in catalog.items()}
    for index, line in enumerate(lines[1:], 1):
        prefix = f"{index}. "
        if not line.startswith(prefix):
            return False, "Invalid scheme list numbering."
        if remaining.pop(normalize_text(line[len(prefix):]), None) is None:
            return False, "Unsupported or duplicate scheme in answer."
    return True, "Scheme list verified."


def output_guardrail(answer, records, *, scheme_list=False):

    if not isinstance(answer, str) or not answer.strip():

        return False, "Empty response generated."

    context = json.dumps(
        records,
        ensure_ascii=False
    )

    normalized_answer = normalize_text(answer)

    # Check for sensitive information

    for pattern in SENSITIVE_PATTERNS:

        if re.search(pattern, normalized_answer):

            return False, (
                "Potential sensitive information detected."
            )

    # Check common credential formats

    if re.search(
        r"\bgsk_[a-zA-Z0-9_-]{15,}",
        answer
    ):

        return False, "Potential API credential detected."

    # Validate financial amounts

    context_amounts = extract_amounts(context)

    answer_amounts = extract_amounts(answer)

    unsupported_amounts = (
        answer_amounts - context_amounts
    )

    if unsupported_amounts:

        return False, (
            "Unsupported financial amount detected."
        )

    # Validate percentages

    context_percentages = extract_percentages(context)

    answer_percentages = extract_percentages(answer)

    unsupported_percentages = (
        answer_percentages - context_percentages
    )

    if unsupported_percentages:

        return False, (
            "Unsupported percentage detected."
        )

    # Prevent LLM-generated URLs

    if re.search(r"https?://", answer, re.IGNORECASE):

        return False, (
            "Unverified URL detected in generated answer."
        )

    if scheme_list or re.match(r"^Found \d+ matching schemes\b", answer.strip()):
        return verify_scheme_list(answer, records)

    return True, "Output validation passed."
