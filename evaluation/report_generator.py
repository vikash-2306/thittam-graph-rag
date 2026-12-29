"""Detailed snapshots and auditable macro averages."""
import csv
import json
from collections import Counter
from datetime import datetime, timezone

from .dataset_builder import save
from .metrics import METRICS, TIMINGS, stats


def fmt(value):
    return "N/A" if value is None else f"{value:.4f}"


def table(rows):
    counts = Counter(r["outcome"] for r in rows)
    lines = [f"Cases: {len(rows)} | " + " | ".join(
        f"{key}: {counts[key]}" for key in ("PASS", "FAIL", "SKIPPED", "ERROR"))]
    attempts = sum(r["attempts"] for r in rows)
    limits = sum(r["rate_limits"] for r in rows)
    if limits:
        quotas = Counter(q for row in rows for q in row.get("quotas", ["unknown"] * row["rate_limits"]))
        lines.append("Quota events: " + ", ".join(f"{q} {n}" for q, n in sorted(quotas.items())))
    live = [r for r in rows if r["attempts"]]
    calls = sum(r.get("api_calls", 0) for r in rows)
    errors = sum(r.get("api_errors", 0) for r in rows)
    lines.append(f"API error rate: {fmt(errors/calls if calls else None)} ({errors}/{calls} calls).")
    events = [e for r in rows for e in r.get("provider_events", [])]
    lines.append(f"Fallback calls: {sum(e['fallback'] for e in events)}")
    for provider, model in sorted({(e["provider"], e["model"]) for e in events}):
        group = [e for e in events if (e["provider"], e["model"]) == (provider, model)]
        tokens = [e["total_tokens"] for e in group if "total_tokens" in e]
        lines.append(f"{provider} / {model}: {len(group)} calls, "
                     f"{sum(e['status'] == 'rate_limit' for e in group)} rate limits, "
                     f"{sum(tokens) if tokens else 'N/A'} tokens ({len(tokens)}/{len(group)} measured), "
                     f"{fmt(stats(e.get('seconds') for e in group)['mean'])} s mean call latency.")
    lines += [f"Rate-limit events: {limits} / {attempts} attempts. "
              f"Infrastructure error rate: {fmt(counts['ERROR']/len(live) if live else None)} "
              f"({len(live)} uncached cases).",
              "", "| Metric | Mean | Median | P95 | Coverage |",
              "|---|---:|---:|---:|---:|"]
    for key in METRICS + TIMINGS:
        if key in TIMINGS:
            values = [r["actual"].get(key) for r in rows if not r.get("cached")]
        else:
            values = [r["metrics"].get(key) for r in rows]
        s = stats(values)
        lines.append(f"| {key} | {fmt(s['mean'])} | {fmt(s['median'])} | {fmt(s['p95'])} "
                     f"| {s['n']}/{len(rows)} |")
    return "\n".join(lines)


def summary(data):
    rows = data["rows"]
    lines = ["# Thittam evaluation", f"Mode: {data['mode']} | Model: {data['model']}",
             "Offline fixtures are harness checks only. Pending scores are provisional.",
             "Times in seconds. Fact support and word overlap are proxies. N/A means no evidence."]
    lines.append("For instrumented runs, local processing is elapsed time outside classification, "
                 "database queries and generation. Offline fixture access is local. "
                 "Legacy retrieval time overlaps these stages. Provider events in JSON and CSV "
                 "record request seconds and case retry index, with sanitized diagnostics on failure.")
    if data.get("rescored_from"):
        lines.insert(1, f"Offline rescore of {data['rescored_from']}. "
                     "Timings and API counts belong to the original run.")
    if "provider" in data:
        lines.insert(1, "Provider policy: " + data["provider"])
    for status, title in [("approved", "Reviewed"), ("pending", "Pending / provisional")]:
        group = [r for r in rows if r["review_status"] == status]
        if not group:
            continue
        lines.extend(["## " + title, table(group)])
        for category in sorted({r["category"] for r in group}):
            lines.extend(["### " + category, table([r for r in group if r["category"] == category])])
    return "\n\n".join(lines)


def report(folder, data):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    base = folder / ("evaluation_results_" + stamp)
    save(base.with_suffix(".json"), data)
    fields = ["mode", "model", "provider_policy", "provider", "models_used", "fallback_count",
              "input_tokens", "output_tokens", "total_tokens", "provider_events",
              "id", "category", "review_status", "question", "conversation_history",
              "expected_answer", "answer", "expected_status", "status", "expected_intent", "intent",
              "expected_entity", "entity", "expected_scheme_ids", "retrieved_scheme_ids",
              "expected_sources", "sources", "guardrails", *METRICS, *TIMINGS, "outcome", "reason",
              "attempts", "rate_limits", "quotas", "api_calls", "api_errors", "cached", "injected",
              "retrieval_method", "guardrail_reason"]
    with base.with_suffix(".csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in data["rows"]:
            flat = {**row, **row["actual"], **row["metrics"], "mode": data["mode"], "model": data["model"]}
            flat["provider_policy"] = data.get("provider")
            cells = {}
            for field in fields:
                value = flat.get(field)
                if isinstance(value, (dict, list)):
                    value = json.dumps(value, ensure_ascii=False)
                if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
                    value = "'" + value
                cells[field] = "N/A" if value is None else value
            writer.writerow(cells)
    path = folder / f"evaluation_summary_{stamp}.md"
    path.write_text(summary(data), encoding="utf8")
    return path
