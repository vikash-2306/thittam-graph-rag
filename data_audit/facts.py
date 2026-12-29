"""Compare whole clauses. Never equate two unordered bags of numbers."""
import hashlib
import json
import re
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import urlsplit

from cleaner import FIELD_MAPPING, clean_value
from guardrails import official_scheme_id

LABELS = {**FIELD_MAPPING, "scheme name": "scheme_name", "department": "department",
          "application deadline": "deadline", "last date": "deadline",
          "effective date": "effective_date", "published on": "publication_date",
          "publication date": "publication_date", "effective from": "effective_date",
          "valid until": "validity", "application procedure": "application_process",
          "eligibility": "eligibility", "funding": "funding_pattern",
          "subsidy": "subsidy", "project cost limit": "project_limit",
          "maximum subsidy": "maximum_subsidy", "income limit": "income",
          "age limit": "age_limit", "districts": "district"}
FIELDS = set(LABELS.values()) - {"publication_date", "effective_date", "uploaded_file", "scheme_type"}
REQUIRED = ("scheme_id", "scheme_name", "department", "source_url", "description", "beneficiaries")
RANK = ("NONE", "LOW", "MEDIUM", "HIGH", "CRITICAL")


def norm(v):
    return " ".join(str(v or "").casefold().split())


def valid(url, sid):
    return (isinstance(url, str) and bool(sid) and
            official_scheme_id(url) == "Scheme:" + str(sid)
            and urlsplit(url).query == "id=" + str(sid)
            and not urlsplit(url).fragment and not re.search(r"\s", url))


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def fields(text):
    out = {}
    active = None
    for line in text.splitlines():
        label, sep, value = line.strip().partition(":")
        if norm(label) == "scheme details":
            active = None
            continue
        if norm(label).startswith(("content owned", "site designed", "disclaimer")):
            break
        if sep and norm(label) in LABELS:
            active = LABELS[norm(label)]
            value = clean_value(value)
            if out.get(active) and norm(value) != norm(out[active]):
                out.setdefault("_conflicts", []).append([active, out[active], value])
            out[active] = value
        elif active and line.strip():
            out[active] = clean_value((out[active] or "") + " " + line.strip())
    return out


MONEY = re.compile(r"(?<!\w)(?:rs\.?|re\.?|inr|₹)\s*(\d[\d,]*(?:\.\d+)?)"
                   r"(?:\s*(lakhs?|lacs?|crores?|thousand)\b)?(?:\s*/-)?", re.I)


def canonical(value):
    def amount(m):
        number, scale = m.groups()
        if "," in number and not re.fullmatch(r"\d{1,3}(?:(?:,\d{2})*,\d{3}|(?:,\d{3})+)(?:\.\d+)?", number):
            return m[0]
        scale = (scale or "").rstrip("s")
        factor = {"lakh": 100000, "lac": 100000, "crore": 10000000, "thousand": 1000}.get(scale, 1)
        return "inr " + format((Decimal(number.replace(",", "")) * factor).normalize(), "f")
    value = MONEY.sub(amount, norm(value))
    return re.sub(r"(\d)\s*(?:per cent\b|percent\b|%)", r"\1%", value)


def issue(row, code, severity, stage, field, stored=None, observed=None):
    row["detected_issues"].append(dict(code=code, severity=severity, stage=stage, field=field))
    row["supporting_evidence"].append(dict(stage=stage, field=field, stored=stored, observed=observed))


def compare(row, stored, other, stage, keys):
    for key in sorted(keys):
        a, b = stored.get(key), other.get(key)
        if norm(a) == norm(b) and (key != "source_url" or a == b):
            continue
        if key != "source_url" and canonical(a) == canonical(b):
            issue(row, "format_difference", "LOW", stage, key, a, b)
            continue
        if key == "department":
            code = "department_mismatch"
        elif key in {"funding_pattern", "maximum_subsidy", "subsidy", "project_limit"}:
            code = "funding_discrepancy"
        elif key in {"eligibility", "income", "district", "age_from", "age_to", "age_limit", "community"}:
            code = "eligibility_difference"
        else:
            code = "field_difference"
        issue(row, code, "HIGH", stage, key, a, b)


def current_review(row):
    """A portal match alone cannot establish policy currency."""
    review = row.get("manual_evidence") or {}
    try:
        today = datetime.now(timezone.utc).date()
        verified = datetime.fromisoformat(review["verified_at"])
        effective = datetime.fromisoformat(review["effective_from"]).date()
        end = datetime.fromisoformat(review["valid_through"]).date()
        link = urlsplit(review["order_url"])
        return (review["all_facts_confirmed"] is True and bool(review["page_reference"].strip())
                and verified.tzinfo is not None and verified <= datetime.now(timezone.utc)
                and effective <= verified.date() <= today <= end
                and link.scheme == "https" and (link.hostname or "").endswith(".gov.in")
                and link.path.strip("/") and review["order_url"] != row["source_url"]
                and bool(row.get("source_content_hash")) and bool(row.get("record_hash"))
                and review["source_content_hash"] == row["source_content_hash"]
                and review["record_hash"] == row["record_hash"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def assess(row):
    flags = {x["code"] for x in row["detected_issues"]}
    severity = max((x["severity"] for x in row["detected_issues"]), key=RANK.index, default="NONE")
    status = "UNVERIFIED"
    for codes, label in [
        ({"homepage_redirect"}, "HOMEPAGE_REDIRECT"),
        ({"broken_source", "invalid_url"}, "BROKEN_SOURCE"),
        ({"policy_lead", "expired"}, "POTENTIALLY_OUTDATED"),
        ({"funding_discrepancy", "department_mismatch", "eligibility_difference",
          "field_difference", "conflicting_values", "name_mismatch"}, "CONFLICTING_INFORMATION"),
        ({"missing_required", "missing_information", "missing_content"}, "MISSING_INFORMATION"),
        ({"unexpected_redirect", "content_changed", "duplicate_id", "duplicate_name",
          "invalid_type", "invalid_relationship", "suspicious_department"}, "MANUAL_REVIEW_REQUIRED")
    ]:
        if flags & codes:
            status = label
            break
    else:
        if row.get("page_match"):
            status = "SOURCE_MATCH_ONLY" if row.get("complete_match") else "PARTIALLY_VERIFIED"
        elif severity in ("HIGH", "CRITICAL"):
            status = "MANUAL_REVIEW_REQUIRED"
    if (status == "SOURCE_MATCH_ONLY" and not flags and row.get("http_status") == 200
            and row.get("final_url") == row["source_url"] and current_review(row)):
        row.update(verification_status="VERIFIED", issue_severity="NONE",
                   last_verified_at=row["manual_evidence"]["verified_at"],
                   manual_review_required=False, recommended_action="Recheck before the order expires.")
        return row
    row.update(verification_status=status, issue_severity=severity, manual_review_required=True,
               recommended_action=("Resolve " + ", ".join(sorted(flags)) + ". " if flags else "")
               + "Check the applicable dated government order and record its page and effective period.")
    return row
