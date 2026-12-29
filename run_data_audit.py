"""Independent THITTAM audit. No model calls or writes to project datasets."""
import argparse
import csv
import json
import math
from collections import Counter
from datetime import datetime, timezone

from data_audit.facts import RANK, assess, digest
from data_audit.local import ROOT, audit, database, read
from data_audit.online import Client, save

OUT = ROOT / "reports/data_audit"


def online(rows, records, folder, delay, resume=False, full=False, limit=None, client=None):
    path = folder / "checkpoint.json"
    inputs = ("manual_evidence", "detected_issues", "funding_lineage", "evaluation_cases", "supporting_evidence")
    signature = digest([records, [[r.get(k) for k in inputs] for r in rows], full])
    state = read(path) if resume else dict(signature=signature, full=full, limit=limit, done=[])
    if state["signature"] != signature:
        raise ValueError("Inputs changed. Start a fresh audit.")
    if not resume and path.exists() and not read(path).get("complete"):
        raise ValueError("Unfinished audit. Use --resume to continue.")
    save(path, state)
    client = client or Client(folder, delay)
    for row, record in zip(rows[len(state["done"]):], records[len(state["done"]):]):
        result = client.check(row, record)
        if client.stop:
            return state["done"] + [result], False
        state["done"].append(result)
        save(path, state)
    state["complete"] = True
    save(path, state)
    return state["done"], True


def summary(rows):
    flags = [{i["code"] for i in r["detected_issues"]} for r in rows]
    def count(*codes):
        return sum(bool(f.intersection(codes)) for f in flags)
    levels = Counter(i["severity"] for r in rows for i in r["detected_issues"])
    verified = sum(r["verification_status"] == "VERIFIED" for r in rows)
    return dict(total_schemes=len(rows), verified=verified, unverified=len(rows)-verified,
                broken_links=count("broken_source"), homepage_redirects=count("homepage_redirect"),
                missing_information=count("missing_information", "missing_required", "missing_content"),
                duplicates=count("duplicate_id", "duplicate_name"), near_duplicates=count("near_duplicate"),
                department_mismatches=count("department_mismatch"), suspicious_departments=count("suspicious_department"),
                funding_discrepancies=count("funding_discrepancy"), policy_leads=count("policy_lead"),
                potentially_outdated=count("policy_lead", "expired"),
                **{level.lower()+"_issues": levels[level] for level in reversed(RANK[1:])})


def cell(value):
    if isinstance(value, (list, dict)):
        value = json.dumps(value, ensure_ascii=False)
    if isinstance(value, str) and value.lstrip(" \n\r\t\ufeff")[:1] in ("=", "-", "+", "@"):
        return "'" + value
    return value


def report(rows, extras, mode, complete, folder=OUT):
    for row in rows:
        assess(row)
    rows = sorted(rows, key=lambda r: (-RANK.index(r["issue_severity"]), r["scheme_name"]))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    base = folder / ("audit_" + stamp)
    totals = summary(rows)
    data = dict(mode=mode, complete=complete, summary=totals, unmatched_ids=extras, records=rows)
    save(base.with_suffix(".json"), data)
    keys = list(dict.fromkeys(k for row in rows for k in row))
    with base.with_suffix(".csv").open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, keys)
        writer.writeheader()
        writer.writerows({k: cell(v) for k, v in row.items()} for row in rows)
    lines = ["# THITTAM source and data audit", f"Mode **{mode}** · Complete **{complete}**",
             "Counts refer to affected records except severity totals, which count individual flags.",
             "Unchecked links have unknown availability. Portal agreement alone cannot establish currency.",
             "Eligibility gaps and department mappings are review signals. Optional blanks are listed in JSON and CSV.",
             "## Summary", *[f"- {key.replace('_', ' ')} — {value}" for key, value in totals.items()],
             "## IDs outside the clean dataset", json.dumps(extras), "## Manual review in priority order"]
    for r in rows:
        if not r["manual_review_required"]:
            continue
        lines += [f"### {r['issue_severity']} · {r['scheme_name']} ({r['scheme_id']})",
                  r["verification_status"], r["source_url"], r["recommended_action"]]
        for e in r["supporting_evidence"]:
            lines.append("    " + json.dumps(e, ensure_ascii=False))
    base.with_suffix(".md").write_text("\n\n".join(lines), encoding="utf8")
    print(json.dumps(totals, indent=2), "\n", base)
    return data


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    group = cli.add_mutually_exclusive_group(required=True)
    for option, help_text in dict(offline="Local files only", online="Check portal URLs",
            neo4j="Compare a read-only Neo4j snapshot", full="Online plus Neo4j",
            resume="Continue the online checkpoint", report="Re-export the latest report").items():
        group.add_argument("--" + option, action="store_true", help=help_text)
    cli.add_argument("--limit", type=int)
    cli.add_argument("--delay", type=float, default=3, help="Minimum request interval in seconds")
    args = cli.parse_args()
    if not math.isfinite(args.delay) or args.delay < 1 or args.limit is not None and args.limit < 1:
        cli.error("Use a positive limit and delay of at least one second")
    if args.report:
        path = max(OUT.glob("audit_*.json"), default=None)
        if not path:
            cli.error("No report available")
        data = read(path)
        return report(data["records"], data["unmatched_ids"], data["mode"], data["complete"])
    if args.resume:
        path = OUT / "checkpoint.json"
        if not path.exists():
            cli.error("No online checkpoint")
        state = read(path)
        args.full, args.limit = state["full"], state["limit"]
        args.online = not args.full
    if args.full or args.neo4j:
        try:
            db = database()
        except Exception:
            cli.error("Read-only Neo4j snapshot unavailable. Check service and configuration.")
    else:
        db = None
    rows, records, extras = audit(db)
    rows, records = rows[:args.limit], records[:args.limit]
    complete = True
    if args.online or args.full:
        try:
            rows, complete = online(rows, records, OUT, args.delay, args.resume, args.full, args.limit)
        except KeyboardInterrupt:
            cli.exit(130, "Interrupted. Continue with --resume.\n")
        except ValueError as exc:
            cli.error(str(exc))
    mode = next(k for k in ("full", "online", "neo4j", "offline") if getattr(args, k))
    report(rows, extras, mode, complete)
    if not complete:
        cli.exit(2, "Paused after a source access error. Check access restrictions before --resume.\n")


if __name__ == "__main__":
    main()
