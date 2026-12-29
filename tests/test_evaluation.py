import asyncio
import csv
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from evaluation.adapter import Pipeline, StreamError, application, collect
from evaluation.dataset_builder import DATASET, build, read, validate
from evaluation.evaluator import evaluate, run
from evaluation.metrics import (claims, correctness, entity_match, retrieval, score,
                                stats, support)
from evaluation.report_generator import report


@pytest.fixture
def case():
    return next(c for c in build() if c["category"] == "funding")


@pytest.fixture
def actual(case):
    return dict(status="success", answer="₹300 per farmer for 2 days.",
                retrieved_scheme_ids=case["expected_scheme_ids"], intent="funding",
                entity="Training to Farmers", sources=case["expected_sources"],
                context=[{"funding": case["expected_answer"]}], total_time=.25)


@pytest.mark.parametrize("expected,got,result", [
    (["a"], ["a"], (1, 1, 1)),
    (["a", "b"], ["a", "c"], (.5, .5, .5)),
    (["a"], ["b"], (0, 0, 0)),
    (["a"], [], (None, 0, 0)),
    (["a"], ["a", "a"], (1, 1, 1)),
    ([], [], (None, None, None)),
    (["a"], None, (None, None, None))
])
def test_retrieval(expected, got, result):
    assert retrieval(expected, got) == result


@pytest.mark.parametrize("amount", ["Rs.300", "Rs. 300", "₹300", "INR 300"])
def test_currency(case, amount):
    assert correctness(amount + " per farmer for 2 days", case["expected_facts"]) == 1


@pytest.mark.parametrize("wrong", ["₹5000 per farmer for 2 days", "₹300 per hectare for 2 days",
                                   "₹300 per day", "₹300 total", "₹300 per farmer for 3 days"])
def test_unsupported_funding(case, actual, wrong):
    result = score(case, dict(actual, answer=wrong))
    assert result["answer_correctness"] == result["guardrail_accuracy"] == 0
    assert result["structured_fact_support"] < 1


def test_percentage():
    assert support("24%", ["24 percent"]) == 1
    assert support("25%", ["24%"]) == 0
    assert claims("₹1,12,500 per batch") == claims("INR 112500 per batch")


def test_entity():
    assert entity_match("Training to Farmers", " training TO  FARMERS ") == 1
    assert entity_match("Training to Farmers", "Farmers Training") == 0
    assert entity_match("Unemployed Youth Employment Generation Programme (UYEGP)",
                        "UYEGP", ["UYEGP"]) == 1


def test_sources_and_intent(case, actual):
    result = score(case, actual)
    assert result["intent_accuracy"] == result["source_accuracy"] == 1
    result = score(case, dict(actual, sources=["https://example.invalid"], intent="district"))
    assert result["intent_accuracy"] == result["source_accuracy"] == result["guardrail_accuracy"] == 0
    assert support("https://example.invalid", actual["context"]) == 0


def test_guardrails(case, actual):
    assert score(case, dict(actual, status="blocked"))["guardrail_accuracy"] == 0
    for status in ("blocked", "no_data", "clarification"):
        c = dict(question="test", expected_status=status)
        assert score(c, dict(status=status, answer="Declined"))["guardrail_accuracy"] == 1
        assert score(c, actual)["guardrail_accuracy"] == 0


def test_missing():
    assert stats([])["mean"] is None
    assert stats(range(1, 21))["p95"] == 19
    result = score({"question": "test"}, {"answer": "nothing"})
    for name in ("entity_accuracy", "intent_accuracy", "source_accuracy", "memory_accuracy",
                 "guardrail_accuracy", "answer_correctness", "structured_fact_support"):
        assert result[name] is None


def test_dataset():
    cases = build()
    validate(read(DATASET))
    assert len(cases) == 50 and all(c["review_status"] == "pending" for c in cases)
    cases[0]["expected_sources"] = []
    with pytest.raises(ValueError):
        validate(cases)


def test_review_isolated(tmp_path, monkeypatch):
    from evaluation.dataset_builder import review
    cases = build()
    target = tmp_path / "review.json"
    before = DATASET.read_bytes()
    monkeypatch.setattr("builtins.input", Mock(side_effect=["a", "q"]))
    review(cases, target)
    assert read(target)[0]["review_status"] == "approved"
    assert read(target)[1]["review_status"] == "pending"
    assert DATASET.read_bytes() == before


def test_offline_isolation(monkeypatch):
    import socket
    monkeypatch.setattr(socket.socket, "connect", lambda *a: pytest.fail("network access"))
    with application(True) as modules:
        pipeline = Pipeline(modules, True)
        tests = [c for c in build() if c["category"] == "memory"]
        for c in tests:
            assert evaluate(c, pipeline)["metrics"]["memory_accuracy"] == 1
        assert pipeline(tests[0])["current_scheme"] == "Training to Farmers"
        assert pipeline(build()[-2])["status"] == "clarification"
        assert evaluate(build()[16], pipeline)["metrics"]["intent_accuracy"] == 1
        injected = next(c for c in build() if c["expected_intent"] == "beneficiary")
        assert evaluate(injected, pipeline)["metrics"]["intent_accuracy"] is None


class ApiError(Exception):
    def __init__(self, code, hint="3"):
        self.response = SimpleNamespace(status_code=code, headers={"Retry-After": hint})


def test_retry(case, actual, monkeypatch):
    # Exercise the upper bound deterministically. Other jitter values are tested separately.
    monkeypatch.setattr("evaluation.evaluator.random.uniform", lambda low, high: high)
    sleep = Mock()
    invoke = Mock(side_effect=[ApiError(429), actual])
    row = evaluate(case, invoke, sleep=sleep)
    sleep.assert_called_once_with(3)
    assert row["outcome"] == "PASS" and row["attempts"] == 2
    invoke = Mock(side_effect=ApiError(429, ""))
    sleep = Mock()
    row = evaluate(case, invoke, sleep=sleep)
    assert [a.args[0] for a in sleep.call_args_list] == [1, 2]
    assert row["metrics"] == {} and row["outcome"] == "ERROR"
    assert row["reason"] == "rate_limit" and invoke.call_count == 3


@pytest.mark.parametrize("code", [400, 401, 403, 422, 429])
def test_no_retry(case, code):
    invoke = Mock(side_effect=ApiError(code, "864"))
    assert evaluate(case, invoke)["outcome"] == "ERROR"
    assert invoke.call_count == 1


def test_checkpoint(case, actual, tmp_path):
    cases = [case, dict(case, id="next")]
    invoke = Mock(side_effect=[actual, KeyboardInterrupt()])
    args = (cases, invoke, tmp_path, "fixture", "mock")
    assert len(run(*args, include_pending=True)) == 1
    invoke.side_effect = [actual]
    rows = run(*args, include_pending=True, resume=True)
    assert len(rows) == 2 and invoke.call_count == 3
    with pytest.raises(ValueError):
        run(*args, resume=True)


def test_pending_cache_and_reports(case, actual, tmp_path):
    invoke = Mock(return_value=actual)
    args = ([case], invoke, tmp_path, "fixture", "mock")
    assert run(*args)[0]["outcome"] == "SKIPPED"
    invoke.assert_not_called()
    run(*args, cache=True, include_pending=True)
    rows = run(*args, cache=True, include_pending=True)
    assert rows[0]["cached"] and invoke.call_count == 1
    path = report(tmp_path, dict(mode="fixture", model="mock", rows=rows))
    assert "Pending / provisional" in path.read_text(encoding="utf8")
    assert read(next(tmp_path.glob("evaluation_results*.json")))["rows"] == rows
    with next(tmp_path.glob("*.csv")).open(encoding="utf-8-sig") as f:
        assert next(csv.DictReader(f))["answer"] == actual["answer"]


async def stream(*items):
    for item in items:
        yield item


def test_stream():
    events = stream(dict(type="status"), dict(type="token", text="A"),
                    dict(type="token", text="B"),
                    dict(type="done", result=dict(status="success", answer="AB")))
    result = asyncio.run(collect(events, time.perf_counter()))
    assert result["answer"] == "AB" and result["first_token_time"] >= 0


def test_interrupted_stream():
    for events in [stream(dict(type="token", text="draft")),
                   stream(dict(type="error", retry_after=3)),
                   stream(dict(type="done", result=dict(status="success", answer="incomplete")))]:
        with pytest.raises(StreamError):
            asyncio.run(collect(events, time.perf_counter()))


def test_rate_limit_pauses_batch(case, tmp_path):
    invoke = Mock(side_effect=ApiError(429, "600"))
    rows = run([case, dict(case, id="next")], invoke, tmp_path,
               "live", "mock", include_pending=True)
    assert len(rows) == 1 and rows[0]["reason"] == "rate_limit"
    invoke.assert_called_once()


def test_no_secret_on_error(case, tmp_path, monkeypatch):
    monkeypatch.setenv("EVALUATION_TEST_PASSWORD", "test-sensitive-value")
    rows = run([case], lambda _: {"answer": "test-sensitive-value"}, tmp_path,
               "live", "mock", include_pending=True, cache=True)
    assert rows[0]["outcome"] == "ERROR"
    assert "test-sensitive-value" not in (tmp_path / "checkpoint_live.json").read_text()


def test_api_observation():
    from evaluation.adapter import track_api
    client = SimpleNamespace(create=Mock(return_value="ok"))
    model = SimpleNamespace(client=client, async_client=SimpleNamespace(create=None))
    counts = dict(calls=0, errors=0)
    with track_api(model, counts):
        assert client.create() == "ok"
    client.create.side_effect = ApiError(401)
    with track_api(model, counts), pytest.raises(ApiError):
        client.create()
    assert counts == dict(calls=2, errors=1)


def test_live_adapter_without_network(case):
    # Exercise generation and context capture with a synthesis request.
    case = dict(case, question="Explain how to calculate the funding for " + case["expected_entity"])
    with application(True) as modules:
        memory, chat, direct, retriever = modules
        retriever.llm = SimpleNamespace(client=SimpleNamespace(create=None),
                                        async_client=SimpleNamespace(create=None))
        retriever.extract_intent = lambda q: dict(intent="funding", entity=case["expected_entity"])
        retriever.execute_query = lambda i, e: [dict(
            scheme=e, source=case["expected_sources"][0], funding="Rs.300 per farmer for 2 days.")]

        def retrieve(q):
            info = retriever.extract_intent(q)
            return dict(**info, status="success",
                        context=retriever.execute_query(info["intent"], info["entity"]))

        chat.retrieve = retrieve
        chat.generate_answer = lambda q, context: "INR 300 per farmer for 2 days."
        row = evaluate(case, Pipeline(modules, False))
        assert row["outcome"] == "PASS"
        assert row["actual"]["retrieved_scheme_ids"] == case["expected_scheme_ids"]
        assert "Rs.300" in row["actual"]["llm_context"]


def test_streaming_adapter_with_fake_model(case, monkeypatch):
    case = dict(case, question="Explain how to calculate the funding for " + case["expected_entity"])
    import sys
    from langchain_core.language_models.fake_chat_models import FakeListChatModel
    import stream_graph

    with application(True) as modules:
        retriever = modules[-1]
        model = FakeListChatModel(responses=[case["expected_answer"]])
        retriever.llm = SimpleNamespace(client=SimpleNamespace(create=None),
                                        async_client=SimpleNamespace(create=None))
        retriever.extract_intent = lambda q: dict(intent="funding", entity=case["expected_entity"])
        retriever.execute_query = lambda i, e: [dict(
            scheme=e, source=case["expected_sources"][0], funding=case["expected_answer"])]

        def retrieve(q):
            info = retriever.extract_intent(q)
            return dict(**info, status="success",
                        context=retriever.execute_query(info["intent"], info["entity"]))

        retriever.retrieve = retrieve
        monkeypatch.delitem(sys.modules, "stream_backend", raising=False)
        pipeline = Pipeline(modules, False, streaming=True)
        pipeline.backend.model = model
        row = evaluate(case, pipeline)
        assert row["outcome"] == "PASS", row["reason"]
        assert row["actual"]["first_token_time"] is not None
        assert row["actual"]["answer"] == case["expected_answer"]
        assert case["expected_answer"] in row["actual"]["llm_context"]
