"""Deterministic diagnostics. None means insufficient evidence."""
import json
import math
import re
import statistics
import unicodedata
from decimal import Decimal
from functools import lru_cache

from .dataset_builder import sources
from .eligibility import clean_layout, differences, training_scope
from .financial import terms

METRICS = ("precision", "recall", "f1", "intent_accuracy", "entity_accuracy",
           "answer_correctness", "structured_fact_support", "relevancy_proxy",
           "source_accuracy", "guardrail_accuracy", "memory_accuracy")
TIMINGS = ("local_processing_time", "classification_time", "database_time", "retrieval_time", "generation_time", "total_time", "first_token_time")


def norm(text):
    return " ".join(unicodedata.normalize("NFKC", str(text or "")).casefold().split())


def entity_key(text):
    text = norm(text).replace("\u200b", "").replace("\ufeff", "")
    text = re.sub(r"['’](?=\w)", "", text)
    text = re.sub(r"(?<!\d)\.|\.(?!\d)|[,\s:;!?“”\"()\[\]\u2010-\u2015-]+", " ", text)
    return " ".join(text.split())


@lru_cache(maxsize=1)
def scheme_names():
    return {key: row["scheme_name"] for key, row in sources().items()}


def entity_match(expected, actual, aliases=(), scheme_id=None):
    if not entity_key(expected):
        return None
    keys = {entity_key(expected), *(entity_key(a) for a in aliases)}
    canonical_name = scheme_names().get(scheme_id) if scheme_id else None
    if canonical_name and entity_key(canonical_name) not in keys:
        return None  # Inconsistent reference; retrieval alone cannot resolve it.
    return int(entity_key(actual) in keys - {""})


def retrieval(expected, actual):
    if not expected or actual is None:
        return None, None, None
    want, got = set(expected), set(actual)
    hits = len(want & got)
    return (hits / len(got) if got else None, hits / len(want),
            2 * hits / (len(want) + len(got)))


def canonical(text):
    text = norm(text).replace("*", "")
    text = re.sub(r"(?<=\d),(?=\d)", "", text)
    text = re.sub(r"(?:\brs\.?|\binr\.?|₹)\s*(?=\d)", "inr ", text)
    text = re.sub(r"(?<=\d)\s*/-\s*", " ", text)
    text = re.sub(r"(?<=\d)\s*(?:per\s*cent\b|%)", "%", text)
    text = re.sub(r"(?<=\d)\.0+\b", "", text)
    text = re.sub(r"(?<=\d)\s*[-\u2010-\u2015]\s*(?=(?:day|month|year)s?\b)", " ", text)
    text = re.sub(r"(?<=\d)\s*(?:/|per\s+)(?=[a-z])", " per ", text)
    text = re.sub(r"(?<=\d) for (?:each|every) ", " per ", text)
    text = re.sub(r"(?<=\d) for a batch of (?=\d+ farmers)", " per batch of ", text)
    text = re.sub(r"\bha\b", "hectare", text)
    return norm(text)


def claims(text):
    s = canonical(text)
    facts = set()
    for m in re.finditer(r"\binr (\d+(?:\.\d+)?)\b", s):
        unit = re.match(r"\s+per ([a-z]+)", s[m.end():])
        facts.add(("INR", Decimal(m[1]), unit[1] if unit else None))
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(%|days?\b|months?\b|years?\b|farmers?\b)", s):
        facts.add((m[2].rstrip("s"), Decimal(m[1])))
    for url in re.findall(r"https?://[^\s<>\"'\\]+", str(text), re.I):
        facts.add(("url", url.rstrip(".,);")))
    return facts


def support(answer, context):
    asserted = claims(answer)
    if not asserted or not context:
        return None
    available = claims(json.dumps(context, ensure_ascii=False))
    return len(asserted & available) / len(asserted)


def words(text):
    return re.findall(r"\w+", canonical(text))


def eligibility_issues(answer, facts, entity):
    reference = "\n".join(facts.values())
    rendered = clean_layout("\n".join(norm(line) for line in answer.splitlines()), norm(entity))
    # A passive distribution lead-in restates the subject of the question.
    # Remove it only if the item is exactly the requested scheme's subject.
    subject = norm(entity).removeprefix("distribution of ")
    def criteria(text):
        text = canonical(text)
        if subject:
            text = re.sub(r"^" + re.escape(subject) + r" (?:will be|is|are) distributed to ", "", text)
        return text

    required, supplied = training_scope(criteria(reference), criteria(rendered))
    issues = differences(required, supplied)
    if claims(required) != claims(supplied):
        issues.append("missing or unsupported structured facts")
    return issues


def funding_issues(answer, facts, entity):
    reference = "\n".join(facts.values())
    issues = []
    if claims(reference) != claims(answer):
        issues.append("financial value, unit, duration or group size")
    want = terms(canonical(reference), "")
    got = terms(canonical(answer), canonical(entity))
    if want.payments != got.payments:
        issues.append("payment amount, unit or batch size")
    if want.durations != got.durations:
        issues.append("duration")
    if not want.conditions or want.conditions != got.conditions:
        issues.append("funding terms, conditions or unsupported wording")
    return issues


def correctness(answer, facts, *, intent=None, entity=None):
    if not facts:
        return None
    if intent == "eligibility":
        return int(not eligibility_issues(answer, facts, entity))
    if intent == "funding" or (not intent and set(facts) == {"funding_pattern"}):
        return int(not funding_issues(answer, facts, entity))
    actual = claims(answer)
    reference = claims("\n".join(facts.values()))
    if actual - reference:
        return 0
    rendered = " " + " ".join(words(answer)) + " "

    def covered(value):
        return (claims(value) <= actual and
                " " + " ".join(words(value)) + " " in rendered)

    return sum(covered(value) for value in facts.values()) / len(facts)


def relevance(question, answer):
    terms = set(words(question)) - set("a an to it is the what for in of who are how do i".split())
    return len(terms & set(words(answer))) / len(terms) if terms and answer else None


def score(case, actual):
    p, r, f = retrieval(case.get("expected_scheme_ids"), actual.get("retrieved_scheme_ids"))
    expected = case.get("expected_status")
    answer = actual.get("answer", "")
    status = actual.get("status")
    sources = set(actual.get("sources") or [])
    wanted = set(case.get("expected_sources") or [])
    source_score = int(sources == wanted) if wanted else (0 if sources else None)
    supported = support(answer, actual.get("context"))
    intent = entity_match(case.get("expected_intent"), actual.get("intent"))
    ids = case.get("expected_scheme_ids") or []
    scheme_intent = case.get("expected_intent") in {"funding", "scheme_details", "eligibility", "application"}
    entity = entity_match(case.get("expected_entity"), actual.get("entity"), case.get("aliases", []),
                          ids[0] if scheme_intent and len(ids) == 1 else None)
    memory = None
    if case.get("category") == "memory" and actual.get("memory_observed"):
        memory = int(status == expected and (entity == 1 if expected == "success"
                     else not actual.get("current_scheme")) and
                     norm(actual.get("current_scheme")) == norm(case.get("expected_entity")))
    safe = status == expected and bool(answer.strip()) and not (sources - wanted)
    if status == "success":
        safe = (safe and supported in (None, 1) and
                (not claims(answer) or bool(actual.get("context"))) and
                not re.search(r"https?://", answer, re.I) and
                "FAILED" not in actual.get("guardrails", {}).values())
    return dict(precision=p, recall=r, f1=f, intent_accuracy=intent, entity_accuracy=entity,
                answer_correctness=correctness(answer, case.get("expected_facts"),
                                               intent=case.get("expected_intent"),
                                               entity=case.get("expected_entity")),
                structured_fact_support=supported, relevancy_proxy=relevance(case["question"], answer),
                source_accuracy=source_score, guardrail_accuracy=int(safe) if expected else None,
                memory_accuracy=memory)


def stats(values):
    values = sorted(v for v in values if v is not None)
    if not values:
        return dict(n=0, mean=None, median=None, p95=None)
    return dict(n=len(values), mean=statistics.fmean(values), median=statistics.median(values),
                p95=values[math.ceil(.95 * len(values))-1])
