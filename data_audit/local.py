"""Read snapshots without importing the chatbot, scraper or graph writer."""
import json
import re
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path

from .facts import REQUIRED, FIELDS, assess, compare, fields, issue, norm, valid, clean_value, digest

ROOT = Path(__file__).resolve().parents[1]
REL = {"OFFERS": ("Department", "department"), "BENEFITS": ("Beneficiary", "beneficiaries"),
       "HAS_FUNDING": ("Funding", "funding_pattern"), "PROVIDES": ("Benefit", "benefit_type"),
       "SPONSORED_BY": ("Sponsor", "sponsored_by"), "AVAILABLE_IN": ("District", "districts"),
       "PREFERENCE_FOR": ("Beneficiary", "preferred_groups"),
       "ELIGIBLE_GROUP": ("Beneficiary", "eligible_groups"),
       "HAS_ELIGIBILITY": ("Eligibility", "eligibility_conditions")}


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def now():
    return datetime.now(timezone.utc).isoformat()


def snapshot(driver):
    def fetch(tx):
        nodes = [dict(r["node"], label=next((x for x in r["labels"] if x != "TNSchemeKG"), None))
                 for r in tx.run(
            "MATCH (n:TNSchemeKG) RETURN properties(n) AS node, labels(n) AS labels")
            ]
        edges = [dict(r) for r in tx.run(
            "MATCH (a:TNSchemeKG)-[r]->(b:TNSchemeKG) RETURN a.id AS source, "
            "type(r) AS relationship, b.id AS target, r.scheme_id AS scheme_id, r.source_url AS source_url")]
        return dict(nodes=nodes, relationships=edges)
    with driver.session(default_access_mode="READ") as session:
        return session.execute_read(fetch)


def database():
    from dotenv import dotenv_values
    from neo4j import GraphDatabase
    env = dotenv_values(ROOT / ".env")
    with GraphDatabase.driver(env["NEO4J_URI"], auth=(env["NEO4J_USERNAME"], env["NEO4J_PASSWORD"]),
                              connection_timeout=8, max_transaction_retry_time=10) as driver:
        return snapshot(driver)


def projection(row, graph, stage):
    sid = row["scheme_id"]
    key = "Scheme:" + sid
    nodes = {n.get("id"): n for n in graph["nodes"]}
    scheme = nodes.get(key, {})
    if scheme.get("label") != "Scheme" or sum(n.get("id") == key for n in graph["nodes"]) != 1:
        issue(row, "invalid_relationship", "HIGH", stage, "scheme node", key, scheme.get("label"))
    out = {k: scheme.get(k) for k in ("description", "source_url", "application_process")}
    out["scheme_name"] = scheme.get("name")
    for rel, (label, field) in REL.items():
        out[field] = []
    for edge in graph["relationships"]:
        a, b, rel = (edge.get(k) for k in ("source", "target", "relationship"))
        if key not in (a, b) and edge.get("scheme_id") != sid:
            continue
        owner, target = (b, a) if rel == "OFFERS" else (a, b)
        node = nodes.get(target, {})
        label, field = REL.get(rel, ("", ""))
        if (owner != key or not field or node.get("label") != label or not node.get("name")
                or edge.get("scheme_id") != sid or edge.get("source_url") != row["source_url"]
                or node.get("name") in out[field]):
            issue(row, "invalid_relationship", "HIGH", stage, str(rel), key, edge)
            continue
        out[field].append(node["name"])
    for _, field in REL.values():
        values = sorted(out[field], key=norm)
        out[field] = (values if field not in FIELDS else
                      values[0] if len(values) == 1 else values or None)
    return out


def check(record, records):
    s = {k: v if isinstance(v, str) else "" for k, v in record.items()}
    sid, name, url = (s.get(k, "") for k in ("scheme_id", "scheme_name", "source_url"))
    row = dict(scheme_id=sid, scheme_name=name, source_url=url, checked_at=now(), final_url=None,
               http_status=None, last_verified_at=None, source_content_hash=None,
               source_publication_date=None, source_effective_date=None, detected_issues=[],
               supporting_evidence=[], evaluation_cases=[], source_accessible=None, record_hash=digest(record),
               empty_optional_fields=sorted(k for k in FIELDS - set(REQUIRED) if not clean_value(s.get(k))))
    def flag(code, level, key, other=None):
        issue(row, code, level, "clean", key, record.get(key), other)
    for k, v in record.items():
        if v is not None and not isinstance(v, str):
            flag("invalid_type", "HIGH", k, type(v).__name__)
        elif isinstance(v, str) and not v.strip() and k not in REQUIRED:
            flag("empty_string", "LOW", k)
    for k in REQUIRED:
        if not clean_value(s.get(k)):
            flag("missing_required", "CRITICAL", k)
    for k in ("funding_pattern", "application_process"):
        if not clean_value(s.get(k)):
            flag("missing_information", "MEDIUM", k)
    if not any(clean_value(s.get(k)) for k in ("eligibility", "age_from", "age_to", "income", "community")):
        if not re.search(r"\b(ell?igib\w*|must|only|subject to|who|restricted to|will be trained)\b",
                         norm(s.get("description"))):
            flag("missing_information", "MEDIUM", "eligibility", "No explicit criteria detected in description")
    if not valid(url, sid):
        flag("invalid_url", "HIGH", "source_url")
    if "agricultur" in norm(s.get("department")) and (
            "manufacturer" in norm(s.get("beneficiaries")) or
            re.search(r"\b(msme|industr\w+|tansi|uyegp|tiic)\b", norm(name))):
        flag("suspicious_department", "MEDIUM", "department", [name, s.get("beneficiaries")])
    funding = norm(s.get("funding_pattern"))
    if re.search(r"(?<!\w)\d+/-", funding) and not re.search(r"rs|inr|₹", funding) or re.search(
            r"^\d+ per (kg|quintal)|\d+,\d{1,2}\b(?!,)|reimburseme nt", funding):
        flag("financial_format", "LOW", "funding_pattern")
    for other in records:
        if other is record:
            continue
        if sid and sid == other.get("scheme_id"):
            flag("duplicate_id", "CRITICAL", "scheme_id", other.get("scheme_name"))
        if not name:
            continue
        a, b = norm(name), norm(other.get("scheme_name"))
        if a == b:
            flag("duplicate_name", "HIGH", "scheme_name", other.get("scheme_id"))
        elif (SequenceMatcher(None, a, b).ratio() >= .88 or
              len(a.split("-")[0].strip()) >= 18 and a.split("-")[0].strip() == b.split("-")[0].strip()):
            flag("near_duplicate", "MEDIUM", "scheme_name", [other.get("scheme_id"), b])
    return row


def audit(db=None):
    data = ROOT / "data"
    records = read(data / "clean_schemes.json")
    raw = read(data / "raw_schemes.json")
    graph = read(data / "knowledge_graph.json")
    extraction = read(data / "extraction_checkpoint.json")
    cases = read(ROOT / "evaluation/evaluation_dataset.json")
    leads = read(Path(__file__).with_name("leads.json"))
    reviews = Path(__file__).with_name("manual_evidence.json")
    evidence = read(reviews) if reviews.exists() else {}
    rows = []
    for s in records:
        row = check(s, records)
        sid = row["scheme_id"]
        if sid in evidence:
            row["manual_evidence"] = evidence[sid]
        hits = [r for r in raw if r.get("scheme_id") == sid]
        if len(hits) != 1:
            issue(row, "record_count", "HIGH", "raw", "scheme_id", 1, len(hits))
        for hit in hits:
            source = fields(hit.get("raw_content") or "")
            compare(row, s, hit, "raw metadata vs clean", ["source_url", "scheme_name"])
            compare(row, s, source, "raw page vs clean", FIELDS)
            for key, a, b in source.get("_conflicts", []):
                issue(row, "conflicting_values", "HIGH", "raw", key, a, b)
        ext = extraction.get(sid, {})
        extracted = projection(row, ext.get("graph", dict(nodes=[], relationships=[])), "extraction")
        compare(row, s, extracted, "clean vs extraction", FIELDS.intersection(extracted) | {"source_url"})
        for k, v in ext.get("validated_entities", {}).items():
            if k in extracted and sorted(map(norm, v)) != sorted(map(norm, extracted[k])):
                issue(row, "invalid_relationship", "HIGH", "entities vs extraction", k, v, extracted[k])
        kg = projection(row, graph, "graph")
        compare(row, extracted, kg, "extraction vs graph", kg)
        lineage = dict(raw=[fields(h.get("raw_content") or "").get("funding_pattern") for h in hits],
                       clean=s.get("funding_pattern"), extraction=extracted["funding_pattern"],
                       graph=kg["funding_pattern"], evaluation={})
        row["funding_lineage"] = lineage
        if db is not None:
            actual = projection(row, db, "neo4j")
            lineage["neo4j"] = actual["funding_pattern"]
            compare(row, kg, actual, "graph vs neo4j", kg)
        key = "Scheme:" + sid
        for c in cases:
            ids = c["expected_scheme_ids"]
            if key not in ids:
                continue
            row["evaluation_cases"].append(c["id"])
            stage = "clean vs " + c["id"]
            facts = c["expected_facts"]
            if c["expected_intent"] in ("beneficiary", "district"):
                relations = (["districts"] if c["expected_intent"] == "district" else
                             ["beneficiaries", "eligible_groups", "preferred_groups"])
                groups = [item for rel in relations for item in
                          (kg[rel] if isinstance(kg[rel], list) else [kg[rel]])]
                if not any(norm(c["expected_entity"]) in norm(group) for group in groups):
                    issue(row, "invalid_relationship", "HIGH", stage, "expected_entity",
                          groups, c["expected_entity"])
            if c["expected_status"] == "no_data":
                field = {"funding": "funding_pattern", "application": "application_process",
                         "eligibility": "eligibility"}.get(c["expected_intent"])
                if field and clean_value(s.get(field)):
                    issue(row, "field_difference", "HIGH", stage, field, s[field], "no_data")
            elif facts and norm(c["expected_answer"]) != norm("\n".join(map(str, facts.values()))):
                issue(row, "field_difference", "HIGH", stage, "expected_answer",
                      "Expected facts differ from rendered reference", c["id"])
            if key in facts:
                compare(row, s, {"scheme_name": facts[key]}, stage, ["scheme_name"])
            if len(ids) == 1:
                compare(row, s, facts, stage, FIELDS.intersection(facts))
                if "funding_pattern" in facts:
                    lineage["evaluation"][c["id"]] = facts["funding_pattern"]
            if s.get("source_url") not in c["expected_sources"]:
                issue(row, "field_difference", "HIGH", stage, "source_url", s.get("source_url"), "absent")
        if sid in leads:
            row["supporting_evidence"].append(dict(stage="funding lineage", observed=lineage))
            issue(row, "policy_lead", "CRITICAL", "unverified external lead", "funding_pattern",
                  s.get("funding_pattern"), leads[sid])
        rows.append(assess(row))
    ids = {r["scheme_id"] for r in rows}
    extras = {"raw": {r["scheme_id"] for r in raw}, "extraction": set(extraction),
              "evaluation": {k.removeprefix("Scheme:") for c in cases for k in c["expected_scheme_ids"]}}
    for label, g in (("graph", graph), ("neo4j", db)):
        if g is not None:
            extras[label] = {n["id"].removeprefix("Scheme:") for n in g["nodes"] if n.get("label") == "Scheme"}
            extras[label].update(str(e.get("scheme_id")) for e in g["relationships"])
    return rows, records, {k: sorted(v - ids) for k, v in extras.items() if v - ids}
