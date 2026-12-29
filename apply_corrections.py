"""Preview proposals or explicitly change a reviewed overlay. Never writes Neo4j."""
import argparse
import csv
import json
from datetime import date, datetime, timezone
from pathlib import Path

from data_verification import Ledger, validate, read, rank_sources, digest
from data_audit.local import ROOT
from run_data_audit import cell
from correction_fields import scoped, MONEY, funding


def impact(ledger, c, after):
    sid = c["scheme_id"]
    key = c["graph_scheme_id"]
    partial = scoped(c)
    directory = ledger.rows[sid]["source_url"]
    numeric = {k: after[k] for k in MONEY if k in after} if partial else {}
    financial_label = funding(numeric)
    graph = read(ROOT / "data/knowledge_graph.json")
    old = [e for e in graph["relationships"] if e["scheme_id"] == sid]
    links = {"OFFERS": ("Department", "department"), "BENEFITS": ("Beneficiary", "beneficiaries"),
             "HAS_FUNDING": ("Funding", "funding_pattern"), "HAS_ELIGIBILITY": ("Eligibility", "eligibility")}
    plan = []
    for rel, (label, field) in links.items():
        if partial and field == "funding_pattern" and financial_label:
            label_text = financial_label
            refs = list(dict.fromkeys(s for k in numeric for s in c["field_level_evidence"][k]["sources"]))
        elif field in c["corrected_values"] and after.get(field):
            label_text = after[field]
            refs = c["field_level_evidence"][field]["sources"]
        else:
            continue
        node = label + ":" + label_text.casefold()
        a, b = (node, key) if rel == "OFFERS" else (key, node)
        plan.append(dict(existing=[e for e in old if e["relationship"] == rel],
                         proposed=dict(source=a, relationship=rel, target=b, scheme_id=sid,
                                       source_refs=refs, source_urls=[ledger.sources[s]["url"] for s in refs]),
                         node_name=label_text, numeric_properties=numeric if rel == "HAS_FUNDING" else {}))
    cases = []
    for case in read(ROOT / "evaluation/evaluation_dataset.json"):
        if key not in case["expected_scheme_ids"]:
            continue
        facts = case["expected_facts"].copy()
        ids = case["expected_scheme_ids"].copy()
        urls = case["expected_sources"].copy()
        if case["expected_intent"] == "beneficiary" and after.get("beneficiaries") and case["expected_entity"].casefold() not in after["beneficiaries"].casefold():
            ids.remove(key)
            facts.pop(key, None)
            if directory in urls:
                urls.remove(directory)
        elif len(ids) == 1:
            if partial:
                facts = {k: after[k] for k in facts if after.get(k)}
                if case["expected_intent"] == "scheme_details":
                    facts.update(numeric)
            else:
                facts.update({k: after[k] for k in facts if k in after})
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate proposed scheme ID")
        authoritative = []
        if key in ids:
            for field in facts:
                for ref in c["field_level_evidence"].get(field, {}).get("sources", []):
                    url = ledger.sources[ref]["url"]
                    if url not in authoritative and url != directory:
                        authoritative.append(url)
        elif set(ids) != set(facts) or set(urls) != {ledger.rows[i.removeprefix("Scheme:")]["source_url"] for i in ids}:
            raise ValueError("List evidence does not match retained schemes")
        cases.append(dict(id=case["id"], question=case["question"], current_status=case["review_status"],
                          current_count=len(case["expected_scheme_ids"]), proposed_count=len(ids),
                          proposed_scheme_ids=ids, proposed_facts=facts,
                          proposed_answer=None if partial and numeric.keys() & facts.keys() else "\n".join(map(str, facts.values())),
                          proposed_authoritative_sources=authoritative,
                          proposed_sources=authoritative if key in ids else urls,
                          source_note="Independent review of remaining directory records required" if key not in ids
                          else "Directory preserved only for history. Review proposed facts before composing an answer.",
                          directory_sources=urls, review_policy_sources=c["authoritative_sources"] if key in ids else [],
                          review_required=True))
    audits = []
    for path in sorted((ROOT / "reports/data_audit").glob("audit_*.json")):
        data = read(path)
        for row in data["records"]:
            if row["scheme_id"] == sid:
                audits.append(dict(report=path.name, mode=data["mode"], funding=row.get("funding_lineage")))
    return dict(graph=dict(scheme=key, preview_only=True,
                           properties={**{k: after[k] for k in ("description", "application_process",
                               "original_source_url", "authoritative_source_url") if after.get(k)}, **numeric},
                           relationships=plan, preserve_shared_nodes=True, existing_edges=old),
                cases=cases, historical_audits=audits)


def export(ledger, folder):
    folder.mkdir(parents=True, exist_ok=False)
    def write(name, value):
        (folder / name).write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf8")
    errors, proposals, graphs, cases, simulation, unresolved = [], [], {}, {}, {}, {}
    lines = ["# Correction impact preview", "Review only. No changes to data, approvals or database.",
             "The clean snapshot remains the baseline. Application publishes only the approved overlay.",
             "Rebuild extraction fingerprints and the local graph separately. Review only scheme-specific edges.",
             "Keep shared nodes and unaffected sponsor and benefit edges. No graph writes are included.",
             "Invalidate scheme_routing._index and restart cached sessions after integrating the overlay.",
             "Check deterministic details, funding, eligibility, application, memory and streaming responses.",
             "Review citation handling before deployment. Keep original directory provenance separate.",
             "Re-run audits after a reviewed rollout. Historical reports remain unchanged."]
    with (folder / "comparison.csv").open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(["Correction", "Field", "Original", "Proposed", "Evidence", "Status", "Competing values"])
        for key, c in ledger.proposals.items():
            try:
                after = validate(c, ledger.rows[c["scheme_id"]], ledger.sources)
            except (TypeError, ValueError, KeyError) as exc:
                errors.append([key, str(exc)])
                continue
            result = impact(ledger, c, after)
            graphs[key], cases[key] = result["graph"], result["cases"]
            token = ledger.fingerprint(c)
            sid = c["scheme_id"]
            current = ledger.effective(sid)
            status = ledger.status(key)
            blockers = []
            if status != "APPROVED":
                blockers.append(status)
            if sid in ledger.state["active"]:
                blockers.append("ACTIVE_OVERLAY")
            if status == "APPROVED":
                approval = next(e for e in reversed(ledger.state["events"]) if e["id"] == key)
                if approval["fingerprint"] != token:
                    blockers.append("EVIDENCE_CHANGED")
            try:
                ledger.check_dates(c)
            except ValueError:
                blockers.append("OUTSIDE_APPLICABLE_PERIOD")
            simulated = current if blockers else ledger.reviewed_record(key)
            simulation[key] = dict(status=status, blockers=blockers, would_apply=not blockers,
                                   effective_hash=digest(current), proposed_hash=digest(after),
                                   simulated_hash=digest(simulated),
                                   changed_fields=[f for f in c["corrected_values"] if current.get(f) != after[f]])
            proposals.append(dict(proposal=c, effective_status=ledger.status(key), fingerprint=token,
                                  corrected_record=after, historical_audits=result["historical_audits"],
                                  sources={s: ledger.sources[s] for s in c["authoritative_sources"] + c["conflicting_sources"]}))
            lines += ["## " + key + " — " + ledger.status(key), c["scheme_name"], "Review fingerprint " + token,
                      "", "|Field|Original|Proposed|Evidence|", "|---|---|---|---|"]
            for k, value in c["corrected_values"].items():
                refs = ", ".join(rank_sources(c, ledger.sources, k, date.today()))
                before = c["original_values"][k]
                writer.writerow([cell(x) for x in [key, k, before, value, refs, "PROPOSED", ""]])
                lines.append(f"|{k}|{before if before is not None else '—'}|{value}|{refs}|")
            lines += ["", "### Approval blockers"]
            lines.extend(f"- {k} — {v}" for k, v in c["conflicts"].items())
            if scoped(c):
                unresolved[key] = c["conditions"]
                lines += ["### Unresolved conditions excluded from approval"]
                for field, item in c["conditions"].items():
                    lines.append(f"- {field} — {item['reviewer_notes']}")
                    writer.writerow([key, field, "Unresolved", cell(item["proposed_value"]),
                                     cell(item["source_references"]), "UNRESOLVED", cell(item["competing_values"])])
            lines += ["### Graph changes"]
            for item in graphs[key]["relationships"]:
                edge = item["proposed"]
                lines.append(f"- {edge['source']} → {edge['relationship']} → {edge['target']}")
            lines += ["### Evaluation proposals"]
            lines.extend(f"- {x['id']} — {x['question']} ({x['current_count']} → {x['proposed_count']} schemes)"
                         for x in cases[key])
            lines += ["### Historical audit snapshots"]
            lines.extend("- " + a["report"] for a in result["historical_audits"])
            template = dict(correction_id=key, fingerprint=token, applicability_confirmed=False,
                            confirmed_fields=[], selectable_fields=list(c["corrected_values"]),
                            excluded_conditions=list(c.get("conditions", {})),
                            resolutions={k: dict(source="", reason="") for k in c["conflicts"]})
            write("review_" + str(len(proposals)) + ".json", template)
            if scoped(c):
                write("review_" + key + ".json", template)
    write("preview.json", proposals)
    write("dry_run.json", simulation)
    write("unresolved_conflicts.json", unresolved)
    write("evaluation_sources.json", {k: {case["id"]: case["proposed_authoritative_sources"]
                                          for case in items} for k, items in cases.items()})
    write("evaluation_proposals.json", cases)
    write("neo4j_proposals.json", graphs)
    write("validation_errors.json", errors)
    (folder / "impact.md").write_text("\n".join(lines) + "\n", encoding="utf8")
    (folder / "rollback.md").write_text(
        "# Rollback\nUse --rollback ID --actor NAME to remove the active overlay and append a history event. "
        "Check the original hash and invalidate downstream caches. Backups in data/correction_backups "
        "contain the previous ledger, source registry, proposal and original record. "
        "Any separately deployed database migration needs its own rollback and snapshot.\n", encoding="utf8")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    for option in ("list", "validate", "preview", "dry-run", "check-impact"):
        mode.add_argument("--" + option, action="store_true")
    actions = dict(approve="APPROVED", reject="REJECTED", apply="APPLIED", rollback="ROLLED_BACK")
    for option in actions:
        mode.add_argument("--" + option, metavar="ID")
    parser.add_argument("--actor")
    parser.add_argument("--review", type=Path)
    args = parser.parse_args()
    try:
        ledger = Ledger()
        for name, action in actions.items():
            if key := getattr(args, name):
                result = ledger.change(key, action, args.actor, read(args.review) if args.review else None)
                print(action if result else "Already applied. No change.")
                return
        if args.list:
            for k, c in ledger.proposals.items():
                print(k, ledger.status(k), c["scheme_name"])
            return
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
        folder = ROOT / "reports/corrections" / stamp
        errors = export(ledger, folder)
        print(folder)
        if errors:
            parser.error(str(errors))
        if args.dry_run:
            print(json.dumps(read(folder / "dry_run.json"), indent=2))
        print("Validation passed. No writes outside reports. Human review required.")
    except (KeyError, TypeError, ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
