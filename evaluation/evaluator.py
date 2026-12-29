"""Sequential runner with resumable, mode-specific state."""
import hashlib
import io
import json
import os
import random
import re
import time
from contextlib import redirect_stdout
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from .dataset_builder import read, save
from .metrics import eligibility_issues, funding_issues, score
from rate_limits import quota_kind


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def protect(value):
    """Reject credential-bearing payloads before persistence or display."""
    text = json.dumps(value, ensure_ascii=False)
    if re.search(r"gsk_[\w-]{12,}|Bearer\s+[\w.-]{12,}", text, re.I):
        raise ValueError("Sensitive response")
    for key, secret in os.environ.items():
        if re.search(r"PASSWORD|TOKEN|SECRET|API_KEY|STREAM_KEY|NEO4J_", key, re.I) and secret:
            if len(secret) >= 6 and json.dumps(secret, ensure_ascii=False)[1:-1] in text:
                raise ValueError("Sensitive response")


def retry_delay(error, attempt, cap=60):
    response = getattr(error, "response", None)
    code = getattr(error, "status_code", None) or getattr(response, "status_code", None)
    if code != 429:
        return None
    headers = getattr(response, "headers", {})
    hint = getattr(error, "delay", None) or headers.get("retry-after") or headers.get("Retry-After")
    try:
        seconds = float(hint)
    except (TypeError, ValueError):
        try:
            seconds = (parsedate_to_datetime(str(hint)) - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            seconds = 0
    # Equal jitter spreads concurrent clients without shortening Retry-After.
    ceiling = min(2 ** min(attempt, 10), cap)
    return max(random.uniform(ceiling / 2, ceiling), seconds)


def assess(row):
    """Recompute only derived fields. Never submit an answer for generation."""
    actual = row["actual"]
    if not actual or row["outcome"] == "ERROR":
        return row
    metrics = score(row, actual)
    if actual.get("injected"):
        metrics["intent_accuracy"] = metrics["entity_accuracy"] = None
    failures = [k for k, v in metrics.items()
                if k != "relevancy_proxy" and v is not None and v < 1]
    if actual.get("status") != row["expected_status"]:
        failures.append("status")
    if row["expected_status"] == "success" and metrics["answer_correctness"] is None:
        return dict(row, metrics=metrics, outcome="SKIPPED", reason="No reference facts")
    if row.get("expected_intent") == "eligibility" and "answer_correctness" in failures:
        failures.extend(eligibility_issues(actual["answer"], row["expected_facts"],
                                           row.get("expected_entity")))
    if row.get("expected_intent") == "funding" and "answer_correctness" in failures:
        failures.extend(funding_issues(actual["answer"], row["expected_facts"],
                                       row.get("expected_entity")))
    return dict(row, metrics=metrics, outcome="FAIL" if failures else "PASS",
                reason=", ".join(failures))


def record_calls(row, events):
    """Count calls even when the primary failed and the fallback succeeded."""
    row["provider_events"] = events
    row["api_calls"] = len(events)
    row["api_errors"] = sum(e["status"] != "success" for e in events)
    row["fallback_count"] = sum(e["fallback"] for e in events)
    row["provider"] = ", ".join(dict.fromkeys(e["provider"] for e in events)) or "none"
    row["models_used"] = ", ".join(dict.fromkeys(e["model"] for e in events)) or "none"
    for key in ("input_tokens", "output_tokens", "total_tokens"):
        values = [e[key] for e in events if key in e]
        row[key] = sum(values) if values else None
    limits = [e["quota"] for e in events if e["status"] == "rate_limit"]
    if limits:
        row.update(rate_limits=len(limits), quotas=limits)


def evaluate(case, invoke, retries=2, sleep=time.sleep, delay=0):
    row = dict(case, attempts=0, rate_limits=0, reason="", metrics={}, actual={})
    counts = getattr(invoke, "api_counts", None)
    before = counts.copy() if isinstance(counts, dict) else {}
    events = getattr(invoke, "provider_events", None)
    offset = len(events) if isinstance(events, list) else 0
    for attempt in range(retries + 1):
        row["attempts"] += 1
        attempt_offset = len(events) if isinstance(events, list) else 0
        try:
            with redirect_stdout(io.StringIO()):
                actual = invoke(case)
            protect(actual)
            row = assess(dict(row, actual=actual, outcome=""))
            return row
        except Exception as error:
            wait = retry_delay(error, attempt)
            if wait is not None:
                row["rate_limits"] += 1
                row.setdefault("quotas", []).append(quota_kind(error))
                row["retry_at"] = time.time() + wait
                if attempt < retries and wait <= 60:
                    try:
                        sleep(max(delay, wait))
                    except KeyboardInterrupt:
                        # Return the pending error so run() checkpoints the
                        # provider's deadline before stopping this batch.
                        row.update(outcome="ERROR", reason="rate_limit")
                        return row
                    row.pop("retry_at")
                    continue
            row.update(outcome="ERROR", reason="rate_limit" if wait is not None else type(error).__name__)
            return row
        finally:
            for key, initial in before.items():
                row["api_" + key] = counts[key] - initial
            if isinstance(events, list):
                for event in events[attempt_offset:]:
                    event["retry_count"] = attempt
                record_calls(row, events[offset:])


def run(cases, invoke, folder, mode, model, *, include_pending=False,
        resume=False, cache=False, retries=2, delay=0, show=None, checkpoint_name=None):
    if checkpoint_name and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", checkpoint_name):
        raise ValueError("Use a simple checkpoint name")
    suffix = "_" + checkpoint_name if checkpoint_name else ""
    path = folder / f"checkpoint_{mode}{suffix}.json"
    provider = getattr(invoke, "provider", None)
    provider = provider if isinstance(provider, str) and mode.startswith("live") else None
    identity = [provider, model] if provider else model
    signature = digest([cases, mode, identity, include_pending])
    rows = []
    if resume:
        if not path.exists():
            raise ValueError("No checkpoint for this mode")
        state = read(path)
        if state["signature"] != signature:
            raise ValueError("Checkpoint differs. Use the same dataset, model, filters and review options.")
        rows = state["rows"]
    # A retry replaces its own slot only after completion. Keep the previous
    # error and any later completed rows if this process is interrupted again.
    positions = {row["id"]: i for i, row in enumerate(rows)}
    rows = [assess(row) for row in rows]
    invoked = False
    try:
        for i, case in enumerate(cases, 1):
            index = positions.get(case["id"])
            previous = rows[index] if index is not None else None
            if previous and previous["outcome"] != "ERROR":
                continue
            protect(case)
            cache_path = folder / "cache" / (digest([mode, identity, case]) + ".json")
            if case["review_status"] != "approved" and not include_pending:
                row = dict(case, attempts=0, rate_limits=0, actual={}, metrics={},
                           reason="Pending review", outcome="SKIPPED")
            elif cache and not previous and cache_path.exists():
                row = evaluate(case, lambda _: read(cache_path))
                row.update(cached=True, attempts=0)
            else:
                remaining = previous.get("retry_at", 0) - time.time() if previous else 0
                if remaining > 60:
                    print(f"Rate limit still active. Resume in {remaining:.0f} seconds.")
                    break
                wait = max(remaining, delay if invoked else 0)
                if wait > 0:
                    time.sleep(wait)
                invoked = True
                row = evaluate(case, invoke, retries, delay=delay)
                if cache and row["outcome"] in {"PASS", "FAIL"}:
                    save(cache_path, row["actual"])
            if previous:
                if previous.get("provider_events") and "provider_events" in row:
                    combined = previous["provider_events"] + row["provider_events"]
                    record_calls(row, combined)
                else:
                    row["quotas"] = previous.get("quotas", ["unknown"] * previous["rate_limits"]) + row.get("quotas", [])
                    for key in ("rate_limits", "api_calls", "api_errors"):
                        row[key] = previous.get(key, 0) + row.get(key, 0)
                row["attempts"] += previous["attempts"]
                rows[index] = row
            else:
                rows.append(row)
            save(path, dict(signature=signature, rows=rows))
            if show:
                show(i, len(cases), row)
            if row["reason"] == "rate_limit":
                print("Provider rate limit (" + row["quotas"][-1] + "). Paused. Resume later with --resume.")
                break
    except KeyboardInterrupt:
        save(path, dict(signature=signature, rows=rows))
        print("Cancelled. Completed cases saved. Use --resume with the same options.")
    return rows
