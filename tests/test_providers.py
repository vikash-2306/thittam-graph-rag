"""All provider responses are local. Never load real credentials or contact an API."""
import json
import sys
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest
from google.genai import types
from google.genai.errors import ClientError
from langchain_core.language_models.fake_chat_models import FakeListChatModel

import llm_provider as lp
from evaluation.adapter import Pipeline, application
from evaluation.dataset_builder import DATASET, read
from evaluation.evaluator import evaluate
from evaluation.report_generator import report
from stream_graph import build_graph, events

MESSAGES = [("system", "Be concise"), ("human", "Question")]


class Failure(Exception):
    def __init__(self, status, wait="17"):
        self.status_code = status
        self.response = NS(headers={"retry-after": wait})
        super().__init__("tokens per minute; sensitive-provider-body")


def response(text):
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(parts=[types.Part(text=text)]))],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=7, candidates_token_count=2, total_token_count=9))


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    import socket
    connect = socket.socket.connect

    def local_only(sock, address):
        # Windows asyncio uses a loopback socket pair for its wakeup pipe.
        if address[0] not in ("127.0.0.1", "::1"):
            pytest.fail("Unexpected network access")
        return connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", local_only)
    monkeypatch.setenv("GROQ_API_KEY", "fake-primary-credential")
    monkeypatch.setenv("GEMINI_API_KEY", "fake-secondary-credential")
    monkeypatch.setenv("GEMINI_MODEL", "test-gemini")
    monkeypatch.setenv("GROQ_MODEL", "test-groq")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)


@pytest.fixture
def clients(monkeypatch):
    groq = Mock()
    groq.bind.return_value = groq
    groq.invoke.return_value = NS(content="Primary", usage_metadata={"total_tokens": 8})
    google = Mock()
    google.generate_content.return_value = response("Secondary")

    async def generate(**kw):
        async def parts():
            for word in ["Hello", " world"]:
                yield response(word)
        return parts()

    google.generate_content_stream = generate

    class Client:
        models = google

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        @property
        def aio(self):
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    monkeypatch.setattr(lp, "_groq_client", lambda *args: groq)
    monkeypatch.setattr(lp, "_google_client", lambda *args: Client())
    return groq, google


def test_official_sdk_request_config():
    # Construct and validate the SDK request locally.
    params = lp._google_request(MESSAGES, "model", True)
    config = types.GenerateContentConfig(**params["config"])
    assert config.response_mime_type == "application/json"
    assert not config.automatic_continuation
    with lp._google_client("fake-secondary-credential") as client:
        assert client.models is not None


@pytest.mark.asyncio
async def test_sdk_wire_conversion(monkeypatch):
    """Exercise real SDK request serialization and parsing, intercepting before HTTP."""
    from google.genai._api_client import BaseApiClient

    def payload(text):
        return types.HttpResponse(headers={}, body=json.dumps({
            "candidates": [{"content": {"parts": [{"text": text}], "role": "model"}}],
            "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 1, "totalTokenCount": 5}
        }))

    def request(self, *args, **kwargs):
        return payload('{"intent":"district","entity":"Salem"}')

    async def stream(self, *args, **kwargs):
        async def chunks():
            yield payload("OK")
        return chunks()

    monkeypatch.setattr(BaseApiClient, "request", request)
    monkeypatch.setattr(BaseApiClient, "async_request_streamed", stream)
    model = lp.LLMProvider("gemini")
    calls = []
    with lp.provider_scope("gemini", calls):
        assert json.loads(model.invoke(MESSAGES, json_mode=True).content)["entity"] == "Salem"
        assert [chunk.text async for chunk in model.astream(MESSAGES)] == ["OK"]
    assert [entry["total_tokens"] for entry in calls] == [5, 5]


def test_primary_success(clients):
    groq, google = clients
    calls = []
    with lp.provider_scope("auto", calls):
        assert lp.LLMProvider().invoke(MESSAGES).content == "Primary"
    assert calls[0]["total_tokens"] == 8
    assert not calls[0]["fallback"]
    google.generate_content.assert_not_called()


@pytest.mark.parametrize("code", [429, 500, 502, 503, 504, 408])
def test_fallback_and_cooldown(clients, code, monkeypatch):
    groq, google = clients
    groq.invoke.side_effect = Failure(code)
    calls = []
    router = lp.LLMProvider()
    clock = Mock(return_value=0)
    monkeypatch.setattr(lp, "time", NS(monotonic=clock, perf_counter=clock))
    with lp.provider_scope("auto", calls):
        assert router.invoke(MESSAGES).content == "Secondary"
        clock.return_value = 16
        assert router.invoke(MESSAGES).content == "Secondary"
        groq.invoke.assert_called_once()
        clock.return_value = 18
        groq.invoke.side_effect = None
        assert router.invoke(MESSAGES).content == "Primary"
    assert [c["provider"] for c in calls] == ["groq", "gemini", "gemini", "groq"]
    assert calls[1]["fallback"] and calls[1]["total_tokens"] == 9
    assert "credential" not in json.dumps(calls)


@pytest.mark.parametrize("code", [400, 401, 403, 404, 422])
def test_permanent_failure_does_not_retry_or_switch(clients, code):
    groq, google = clients
    groq.invoke.side_effect = Failure(code)
    with pytest.raises(lp.ProviderError) as caught:
        lp.LLMProvider().invoke(MESSAGES)
    assert "sensitive-provider-body" not in str(caught.value)
    groq.invoke.assert_called_once()
    google.generate_content.assert_not_called()


def test_explicit_selection_and_json(clients):
    groq, google = clients
    groq.invoke.side_effect = Failure(429)
    router = lp.LLMProvider()
    with lp.provider_scope("groq", []), pytest.raises(lp.ProviderError):
        router.invoke(MESSAGES)
    google.generate_content.assert_not_called()
    google.generate_content.return_value = response('{"intent":"district","entity":"Salem"}')
    with lp.provider_scope("gemini", []):
        result = router.invoke(MESSAGES, json_mode=True)
    assert json.loads(result.content)["entity"] == "Salem"
    request = google.generate_content.call_args.kwargs
    assert request["model"] == "test-gemini"
    assert request["config"]["system_instruction"] == "Be concise"
    assert request["config"]["response_mime_type"] == "application/json"
    assert request["contents"][0]["parts"][0]["text"] == "Question"
    groq.invoke.assert_called_once()


def test_gemini_error_is_sanitized_and_strict(clients):
    groq, google = clients
    google.generate_content.side_effect = ClientError(429, {
        "error": {"message": "sensitive-provider-body", "details": [
            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "75s"}]}})
    with pytest.raises(lp.ProviderError) as caught:
        lp.LLMProvider("gemini").invoke(MESSAGES)
    assert caught.value.delay == 75
    assert "sensitive" not in str(caught.value)
    groq.invoke.assert_not_called()


def test_both_unavailable(clients):
    groq, google = clients
    groq.invoke.side_effect = Failure(429)
    google.generate_content.side_effect = Failure(429, "42")
    router = lp.LLMProvider()
    for _ in range(2):
        with pytest.raises(lp.ProviderError) as caught:
            router.invoke(MESSAGES)
        assert caught.value.status_code == 429
        assert 0 < caught.value.delay <= 17
    groq.invoke.assert_called_once()
    google.generate_content.assert_called_once()


class Backend:
    def __init__(self, model):
        self.model = model

    def prepare(self, question, scheme):
        return {"messages": MESSAGES}

    def safe(self, text, plan):
        return "unsafe" not in text

    def block(self, plan):
        return {"status": "output_blocked", "answer": "Blocked"}

    def finish(self, plan, answer, elapsed):
        if not self.safe(answer, plan):
            return self.block(plan)
        return {"status": "success", "answer": answer}


async def streamed(model):
    backend = Backend(model)
    return [item async for item in events(build_graph(backend), backend, "test")]


@pytest.mark.asyncio
async def test_gemini_langgraph_stream_and_guard(clients):
    groq, google = clients
    calls = []
    with lp.provider_scope("gemini", calls):
        output = await streamed(lp.LLMProvider())
    assert [i["text"] for i in output if i["type"] == "token"] == ["Hello", " world"]
    assert output[-1]["result"]["answer"] == "Hello world"
    assert len(calls) == 1 and calls[0]["total_tokens"] == 9
    groq.astream.assert_not_called()

    async def bad(**kw):
        async def pieces():
            yield response("unsafe")
            yield response(" answer")
        return pieces()

    google.generate_content_stream = bad
    output = await streamed(lp.LLMProvider("gemini"))
    assert output[-1]["result"]["status"] == "output_blocked"
    assert all(i["type"] != "token" for i in output)


@pytest.mark.asyncio
async def test_groq_stream_preserves_langchain_tokens(monkeypatch):
    monkeypatch.setattr(lp, "_groq_client", lambda *args: FakeListChatModel(responses=["Hi"]))
    output = await streamed(lp.LLMProvider("groq"))
    assert [i["text"] for i in output if i["type"] == "token"] == ["H", "i"]


@pytest.mark.asyncio
@pytest.mark.parametrize("partial", [True, False])
async def test_stream_switch_only_before_output(clients, partial):
    groq, google = clients
    async def fail(*args, **kwargs):
        if partial:
            yield NS(text="draft")
        raise Failure(503)
    groq.astream = fail
    calls = []
    with lp.provider_scope("auto", calls):
        output = await streamed(lp.LLMProvider())
    if partial:
        assert output[-1]["type"] == "error" and len(calls) == 1
        assert all(i["type"] != "done" for i in output)
    else:
        assert output[-1]["result"]["answer"] == "Hello world"
        assert calls[-1]["fallback"]


def test_evaluation_observes_real_router(clients, tmp_path):
    groq, google = clients
    groq.invoke.side_effect = Failure(429)
    case = next(c for c in read(DATASET) if c["category"] == "funding")
    with application(True) as modules:
        _, chat, _, retriever = modules
        retriever.llm = lp.LLMProvider()
        retriever.execute_query = lambda intent, name: [
            dict(scheme=name, source=case["expected_sources"][0], funding=case["expected_answer"])
        ]

        def retrieve(question):
            retriever.llm.invoke(MESSAGES, json_mode=True)
            return dict(status="success", intent="funding", entity=case["expected_entity"],
                        context=retriever.execute_query("funding", case["expected_entity"]))
        chat.retrieve = retrieve
        retriever.extract_intent = Mock()
        pipeline = Pipeline(modules, False, provider="auto")
        row = evaluate(case, pipeline)
        assert row["outcome"] == "PASS"
        assert (row["api_calls"], row["fallback_count"], row["rate_limits"]) == (2, 1, 1)
        assert row["total_tokens"] == 9 and row["api_errors"] == 1
        assert row["models_used"] == "test-groq, test-gemini"
        path = report(tmp_path, dict(mode="live", provider="auto", model=pipeline.model, rows=[row]))
        assert "test-gemini" in path.read_text(encoding="utf8")
        local = evaluate(read(DATASET)[0], pipeline)
        assert local["provider"] == "none" and local["api_calls"] == 0


def test_connectivity_script_one_mocked_call(clients, monkeypatch, capsys):
    import test_gemini
    monkeypatch.setattr(test_gemini, "load_dotenv", Mock())
    assert test_gemini.main() == 0
    clients[0].invoke.assert_not_called()
    clients[1].generate_content.assert_called_once()
    assert "credential" not in capsys.readouterr().out


@pytest.mark.parametrize("error,status,category,retry", [
    (Failure(503), 503, "server", True),
    (Failure(401), 401, "authentication", False),
    (TimeoutError("sensitive-provider-body"), None, "timeout", True),
])
def test_safe_generation_failure(clients, error, status, category, retry):
    clients[1].generate_content.side_effect = error
    calls = []
    with lp.provider_scope("gemini", calls), pytest.raises(lp.ProviderError):
        lp.LLMProvider().invoke(MESSAGES)
    event, = calls
    assert event["http_status"] == status and event["error_category"] == category
    assert event["retryable"] is retry and event["timed_out"] == (category == "timeout")
    assert event["timeout_seconds"] == 60 and event["seconds"] >= 0
    assert event["retry_count"] == 0 and "sensitive-provider-body" not in json.dumps(event)


def test_eligibility_routes_without_provider(monkeypatch, clients):
    from scheme_routing import local_intent, record_answer
    from evaluation.metrics import score
    with application(True) as modules:
        memory, chat, direct, retriever = modules
        fixture = Pipeline(modules, True)
        retriever.llm = lp.LLMProvider()
        retriever.extract_intent = local_intent
        retriever.execute_query = fixture.fixture_rows

        def retrieve(question):
            parsed = retriever.extract_intent(question)
            return dict(status="success", **parsed, context=retriever.execute_query(**parsed))

        chat.retrieve = retriever.retrieve = retrieve
        monkeypatch.delitem(sys.modules, "stream_backend", raising=False)
        pipelines = [Pipeline(modules, False, stream, "gemini") for stream in (False, True)]
        for case in read(DATASET)[8:11]:
            normal, streamed = [pipeline(case) for pipeline in pipelines]
            assert normal["answer"] == streamed["answer"]
            for result in (normal, streamed):
                assert score(case, result)["answer_correctness"] == 1
                assert result["guardrails"]["output"] == "PASSED"
                assert result["sources"] == case["expected_sources"]
                assert result["context"][0]["description"] in result["answer"]
                if case["id"] == "EVAL_011":
                    assert "Preferred groups" in result["answer"] and "allocation" not in result["answer"]
                assert result["llm_context"] is None
                assert all(result[k] > 0 for k in ("generation_time", "database_time",
                                                    "classification_time", "local_processing_time"))
            record = normal["context"][0]
            for change in (dict(description="Incomplete..."), dict(preferred_groups=["Other"]),
                           dict(source="https://example.invalid")):
                assert not record_answer(case["question"], "eligibility", {**record, **change})
        assert not any(p.provider_events for p in pipelines)
        clients[1].generate_content.assert_not_called()


def test_canonical_templates_only():
    from scheme_routing import local_intent
    name = "Training to Farmers"
    for prefix, intent in [("Explain", "scheme_details"), ("What is the subsidy for", "funding"),
                           ("Who is eligible for", "eligibility"), ("How to apply for", "application")]:
        assert local_intent(prefix + "  " + name.upper() + "?") == dict(entity=name, intent=intent)
        assert local_intent(prefix + " Training?") is None
        assert local_intent(prefix + " " + name + " and other schemes?") is None
    assert local_intent("Am I eligible for " + name + "?") is None
