"""Field-scoped correction views. Disputed evidence stays in the review file."""
from datetime import date

MONEY = ("subsidy_percent", "maximum_subsidy_inr", "maximum_project_cost_inr",
         "promoter_general_percent", "promoter_special_percent")
DISPUTED = {"eligible_activities", "age_general", "age_special", "annual_family_income_inr",
            "income_operator"}
DERIVED = {"description", "eligibility", "funding_pattern", "income", "age_from", "age_to",
           "annual_family_income_below_inr"}


def scoped(c):
    return c.get("approval_mode") == "FIELD_LEVEL"


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def inspect_fields(c, original, sources):
    values = c["corrected_values"]
    check(c["original_source_url"] == original["source_url"] and
          c["authoritative_source_url"] != original["source_url"], "Invalid historical source")
    check(set(c["field_level_evidence"]) == set(values) and
          not (set(values) & (DERIVED | DISPUTED)), "Derived or disputed field cannot be approved")
    refs = set(c["authoritative_sources"])
    check(set(c["supporting_sources"]) <= refs and set(c["conflicts"]) <= set(values),
          "Invalid provenance")
    check(c["verification_status"] == "PENDING_REVIEW", "Invalid verification status")
    if c["source_effective_date"]:
        date.fromisoformat(c["source_effective_date"])
    conditions = c["conditions"]
    check(not set(conditions).intersection(values), "Disputed value in approval set")
    if c["scheme_id"] == "MzM=":
        check(set(conditions) >= DISPUTED, "Missing eligibility conflict")
        check(set(values) <= set(MONEY) | {"department", "beneficiaries", "application_process",
                                         "minimum_education"}, "Unsupported field")
    for name, item in conditions.items():
        check(item["resolution_status"] == "UNRESOLVED" and item["competing_values"]
              and item["proposed_value"] not in item["competing_values"] and item["reviewer_notes"]
              and set(item["effective_period"]) == {"from", "through"}
              and len(set(item["source_references"])) >= 2
              and set(item["source_references"]) <= refs | set(c["conflicting_sources"]),
              "Incomplete conflict: " + name)
    for key, evidence in c["field_level_evidence"].items():
        check(set(evidence["sources"]) <= refs, "Historical source used as authority")
        if key in MONEY:
            check(any(sources[s]["url"] == c["authoritative_source_url"] and
                      sources[s]["kind"] in ("government_order", "department_policy", "scheme_portal")
                      for s in evidence["sources"]), "Missing authoritative financial citation")
    check(any(sources[s]["url"] == c["authoritative_source_url"] for s in refs),
          "Missing primary source")


def funding(values):
    clauses = []
    for field, template in zip(MONEY, (
        "Subsidy: {}% of project cost", "Maximum subsidy: INR {}",
        "Maximum project cost: INR {}", "General promoter contribution: {}%",
        "Special promoter contribution: {}%")):
        if field in values:
            clauses.append(template.format(values[field]))
    if clauses and not all(k in values for k in MONEY):
        clauses.append("Partial financial terms. Confirm outstanding limits and conditions.")
    return ". ".join(clauses) or None


def candidate(c, original, sources):
    """Preview atomic changes only. No approval or derived eligibility implied."""
    inspect_fields(c, original, sources)
    return project(c, original, sources, c["corrected_values"], preview=True)


def project(c, original, sources, fields, *, preview=False):
    """Select an explicit subset. Never copy the proposal's composite descriptions."""
    values = c["corrected_values"]
    check(fields and set(fields) <= values.keys(), "Empty or unreviewable field selection")
    selected = {k: v for k, v in values.items() if k in fields}
    row = original.copy()
    for key in DERIVED | set(values) | set(c["conditions"]):
        row.pop(key, None)
    row.update(selected)
    evidence = {k: {**c["field_level_evidence"][k], "review_required": preview,
                    "urls": [sources[s]["url"] for s in c["field_level_evidence"][k]["sources"]]}
                for k in selected}
    urls = list(dict.fromkeys(url for e in evidence.values() for url in e["urls"]))
    primary = c["authoritative_source_url"] if c["authoritative_source_url"] in urls else urls[0]
    row.update(original_source_url=c["original_source_url"], source_url=primary,
               authoritative_source_url=primary, supporting_sources=[url for url in urls if url != primary],
               conflicting_sources=list(dict.fromkeys(sources[k]["url"] for k in c["conflicting_sources"])),
               field_level_evidence=evidence, source_effective_date=c["source_effective_date"],
               verification_status="PENDING_REVIEW" if preview else "PARTIALLY_VERIFIED",
               unresolved_conditions=sorted(c["conditions"]), eligibility_decision_allowed=False,
               income=None, eligibility=None, description=None, funding_pattern=None)
    if preview:
        return row
    row["funding_pattern"] = funding(selected)
    if "minimum_education" in selected:
        row["eligibility"] = "Minimum education: " + selected["minimum_education"] + ". Other conditions unresolved."
    row["description"] = " ".join(filter(None, (row["funding_pattern"], row["eligibility"],
                                               selected.get("application_process")))) or None
    return row


def income_condition(c, amount):
    """An unresolved threshold or operator cannot produce a boolean answer."""
    threshold = c["conditions"]["annual_family_income_inr"]
    operator = c["conditions"]["income_operator"]
    if any(item["resolution_status"] != "APPROVED" for item in (threshold, operator)):
        return None
    op = operator["proposed_value"]
    check(op in ("<", "<="), "Invalid comparison")
    limit = threshold["proposed_value"]
    return amount < limit if op == "<" else amount <= limit
