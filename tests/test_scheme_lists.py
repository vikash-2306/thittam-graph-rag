"""Exercise the real list renderer and guardrails without Groq or Neo4j."""
import importlib
import sys

import pytest

from evaluation.adapter import Pipeline, application
from evaluation.dataset_builder import DATASET, read, sources
from guardrails import extract_amounts, output_guardrail


@pytest.fixture(scope="module")
def modules():
    with application(True) as loaded:
        yield loaded


@pytest.fixture
def records():
    return [dict(scheme_id=key, scheme=value["scheme_name"], source=value["source_url"])
            for key, value in sources().items()]


@pytest.mark.parametrize("entity,count", [
    ("farmers", 35), ("Manufacturers", 18), ("Agricultural labourers", 1), ("SC/ST", 13)
])
def test_beneficiary_pipeline(modules, entity, count):
    case = next(c for c in read(DATASET) if c["category"] == "beneficiary"
                and c["expected_entity"] == entity)
    result = Pipeline(modules, True)(case)
    assert result["status"] == "success"
    assert result["guardrails"]["output"] == "PASSED"
    assert len(result["context"]) == len(result["sources"]) == count
    assert set(result["retrieved_scheme_ids"]) == set(case["expected_scheme_ids"])
    assert set(result["sources"]) == set(case["expected_sources"])
    assert result["answer"].splitlines()[2:] == [
        f"{i}. {row['scheme']}" for i, row in enumerate(result["context"], 1)
    ]


def test_numbered_line_is_not_currency():
    assert not extract_amounts("32. Training to Farmers\n33. Another item")
    for marker in ("Rs.", "RS", "INR", "₹", "rupees"):
        text = f"Support: **{marker} 33**"
        assert extract_amounts(text) == {33}
        assert not output_guardrail(text, [{"funding": "Rs.300"}])[0]


def test_full_catalog_and_duplicate_rows(modules, records):
    chat = modules[1]
    assert len(records) > 50
    repeated = records + [dict(records[0], scheme="  TRAINING  to farmers ")]
    answer = chat.generate_list_answer("all_schemes", repeated)
    assert answer == chat.generate_list_answer("all_schemes", records)
    assert len(answer.splitlines()[2:]) == len(records)
    assert len(chat.extract_sources(repeated)) == len(records)
    assert output_guardrail(answer, repeated, scheme_list=True)[0]
    # URL-only projections must resolve to the same official IDs.
    projected = [dict(scheme=r["scheme"], source=r["source"]) for r in records]
    assert output_guardrail(answer, projected, scheme_list=True)[0]


def test_reject_tampered_list(modules, records):
    rows = records[:2]
    answer = modules[1].generate_list_answer("beneficiary", rows)
    first, second = [row["scheme"] for row in rows]
    for altered in (
        answer.replace(first, records[2]["scheme"]),  # Real, but not retrieved.
        answer.replace(second, first),
        answer.replace("Found 2", "Found 3"),
        answer.replace("2. ", "3. "),
        answer.split("2. ")[0],
        answer + "3. " + records[2]["scheme"],
        answer + "₹99999",
        answer + "100%",
        answer + "https://example.invalid",
        "Unverified answer"
    ):
        assert not output_guardrail(altered, rows, scheme_list=True)[0]


def test_reject_conflicting_identity(modules, records):
    chat = modules[1]
    row, other = records[:2]
    for invalid in (
        dict(row, scheme_id=other["scheme_id"]),
        dict(row, source="https://example.invalid"),
        dict(row, scheme=other["scheme"]),
        dict(other, scheme=row["scheme"]),
    ):
        rows = [row, invalid]
        answer = chat.generate_list_answer("beneficiary", rows)
        assert not output_guardrail(answer, rows, scheme_list=True)[0]


def test_streaming_list_verification(modules, monkeypatch):
    pipeline = Pipeline(modules, True)
    rows = pipeline.fixture_rows("beneficiary", "farmers")
    monkeypatch.setattr(modules[-1], "retrieve", lambda q: dict(
        status="success", intent="beneficiary", entity="farmers", context=rows))
    monkeypatch.delitem(sys.modules, "stream_backend", raising=False)
    backend = importlib.import_module("stream_backend")
    monkeypatch.setattr(backend, "get_stream_writer", lambda: lambda event: None)
    service = backend.Thittam()
    question = "What schemes are available for farmers?"
    result = service.prepare(question, None)["result"]
    assert result["status"] == "success" and len(result["sources"]) == 35
    monkeypatch.setattr(modules[1], "generate_list_answer", lambda *_: "Unverified answer")
    assert service.prepare(question, None)["result"]["status"] == "output_blocked"


def test_local_lookup_timed_separately(modules):
    pipeline = Pipeline(modules, True)
    result = pipeline(read(DATASET)[0])
    assert result["retrieval_method"] == "Local JSON"
    assert 0 < result["retrieval_time"] <= result["total_time"]
    assert pipeline.api_counts["calls"] == 0
