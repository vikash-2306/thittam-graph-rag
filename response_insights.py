"""Request-local measurements. No prompts, credentials or client objects in the result."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import math
import re
import time

from llm_provider import _observations

_trace = ContextVar("thittam_ui_metrics", default=None)


def measure(field):
    def decorate(fn):
        @wraps(fn)
        def run(*args, **kwargs):
            trace = _trace.get()
            if trace is None:
                return fn(*args, **kwargs)
            start = time.perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                trace[field] = trace.get(field, 0) + time.perf_counter() - start
        return run
    return decorate


@contextmanager
def observe():
    trace, calls = {}, []
    state = _trace.set(trace)
    observer = _observations.set(calls)
    start = time.perf_counter()
    try:
        def finish(result):
            successful = [c for c in calls if c.get("status") == "success"]
            usage = [c.get("total_tokens") for c in calls]
            generated = any(c["operation"] in {"generation", "stream"} for c in successful)
            route = result.get("retrieval_method")
            known = route in {"Local JSON", "Direct Neo4j"} or (
                route == "Graph RAG" and "database_time" in trace)
            result.update(trace, total_time=time.perf_counter() - start,
                          llm_calls=len(calls), fallback_count=sum(bool(c["fallback"]) for c in calls),
                          total_tokens=sum(usage) if all(isinstance(t, int) for t in usage) else None,
                          models_used=list(dict.fromkeys(
                              (c["provider"], c["model"]) for c in successful if safe_model(c["model"]))),
                          deterministic=(False if generated else True if known
                                         and result.get("status") == "success" and not calls else None))
            return result
        yield finish
    finally:
        _observations.reset(observer)
        _trace.reset(state)


def safe_model(value):
    return (isinstance(value, str) and re.fullmatch(r"[\w./:-]{1,90}", value)
            and not re.search(r"gsk_|AIza|sk-|token|password|secret|api.key", value, re.I))


def metadata(result, public_entities):
    def choose(value, options):
        return value if isinstance(value, str) and value in options else None
    def number(value):
        return value if type(value) in (float, int) and math.isfinite(value) and value >= 0 else None

    data = {k: number(result.get(k)) for k in (
        "total_records", "context_records", "classification_time", "database_time", "retrieval_time",
        "generation_time", "total_time", "first_token_time", "llm_calls", "total_tokens", "fallback_count")}
    data.update(status=choose(result.get("status"), ("success", "error", "no_data", "blocked",
                "output_blocked", "input_blocked", "retrieval_blocked", "clarification")),
                intent=choose(result.get("intent"), ("scheme_details", "funding", "application",
                "eligibility", "beneficiary", "district", "all_schemes", "all_districts", "department",
                "out_of_scope", "clarification")),
                retrieval_method=choose(result.get("retrieval_method"), ("Local JSON", "Graph RAG", "Direct Neo4j")),
                entity=choose(result.get("entity"), public_entities))
    for key in ("memory_used", "deterministic"):
        data[key] = result.get(key) if isinstance(result.get(key), bool) else None
    guards = result.get("guardrails") or {}
    data["guardrails"] = {k: choose(guards.get(k), ("PASSED", "FAILED", "SKIPPED", "NOT_RUN"))
                          for k in ("input", "retrieval", "output")}
    models = [(p, m) for p, m in result.get("models_used", []) if p in ("groq", "gemini") and safe_model(m)]
    data["provider"] = ", ".join(dict.fromkeys(p.title() for p, _ in models)) or None
    data["model"] = ", ".join(m for _, m in models) or None
    return data
