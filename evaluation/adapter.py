"""Process-local instrumentation. Run sequentially in the evaluation CLI only."""
import asyncio
import importlib
import json
import sys
import time
from contextlib import ExitStack, contextmanager
from types import ModuleType
from unittest.mock import patch
from scheme_routing import local_intent
from llm_provider import LLMProvider, provider_scope

from .dataset_builder import ROOT, read, related, sources
from .metrics import norm


@contextmanager
def track_api(llm, counts):
    """Count actual completion requests, including the separate intent call."""
    sync_create = llm.client.create
    async_create = llm.async_client.create

    def sync_call(*args, **kwargs):
        counts["calls"] += 1
        try:
            return sync_create(*args, **kwargs)
        except Exception:
            counts["errors"] += 1
            raise

    async def async_call(*args, **kwargs):
        counts["calls"] += 1
        try:
            return await async_create(*args, **kwargs)
        except Exception:
            counts["errors"] += 1
            raise

    with patch.object(llm.client, "create", sync_call), patch.object(llm.async_client, "create", async_call):
        yield


class StreamError(Exception):
    def __init__(self, limited=False, delay=None, quota=None):
        self.status_code = 429 if limited else None
        self.delay = delay
        self.quota = quota


async def collect(events, start):
    pieces = []
    first = None
    async for item in events:
        if item["type"] == "token" and item["text"]:
            if first is None:
                first = time.perf_counter() - start
            pieces.append(item["text"])
        elif item["type"] == "error":
            raise StreamError("retry_after" in item, item.get("retry_after"), item.get("quota"))
        elif item["type"] == "done":
            result = item["result"]
            if result["status"] == "success" and "".join(pieces) != result["answer"]:
                raise StreamError()
            return dict(result, first_token_time=first)
    raise StreamError()


def restore(memory, history, db):
    for turn in history:
        if turn.get("clear"):
            memory.clear()
            continue
        row = db[turn["scheme_id"]]
        question = turn["question"]
        memory.add_message(question, question, {
            "status": "success", "intent": "scheme_details", "entity": row["scheme_name"],
            "answer": row["description"] or row["scheme_name"],
            "sources": [{"scheme": row["scheme_name"], "url": row["source_url"]}]
        })


@contextmanager
def application(offline):
    """Load production routing without importing the credential-dependent retriever offline."""
    if not offline:
        import chatbot
        import memory_chat
        import direct_retrieval
        import retriever
        try:
            yield memory_chat, chatbot, direct_retrieval, retriever
        finally:
            retriever.driver.close()
        return

    stub = ModuleType("retriever")
    stub.llm = stub.driver = None
    stub.MODEL_NAME = "offline fixtures"
    stub.retrieve = stub.execute_query = None
    names = ("memory_chat", "chatbot", "direct_retrieval")
    # Keep the fixture modules private to this command.
    with patch.dict(sys.modules, {"retriever": stub}):
        for name in names:
            sys.modules.pop(name, None)
        modules = [importlib.import_module(name) for name in names]
        yield *modules, stub


class Pipeline:
    def __init__(self, modules, offline, streaming=False, provider="auto"):
        self.memory, self.chat, self.direct, self.retriever = modules
        self.offline = offline
        self.streaming = streaming
        self.db = sources()
        self.graph = read(ROOT / "data/knowledge_graph.json")
        self.nodes = {n["id"]: n for n in self.graph["nodes"]}
        self.keys = {v["source_url"]: k for k, v in self.db.items()}
        self.model = self.retriever.MODEL_NAME
        self.provider = provider
        if isinstance(self.retriever.llm, LLMProvider):
            self.model = self.retriever.llm.label(provider)
            self.provider_events = []
        self.api_counts = {"calls": 0, "errors": 0}
        if streaming:
            from stream_backend import Thittam
            from stream_graph import build_graph, events
            self.backend = Thittam()
            self.graph_runner = build_graph(self.backend)
            self.events = events

    def fixture_rows(self, intent, entity):
        """Read-only fixture projections. These are not Cypher execution results."""
        if intent in {"beneficiary", "district"}:
            ids = related(self.graph, intent, entity)
        else:
            ids = [k for k, v in self.db.items() if norm(entity) in norm(v["scheme_name"])]
        rows = []
        for key in ids:
            row = self.db[key]
            item = dict(scheme=row["scheme_name"], source=row["source_url"])
            if intent == "beneficiary":
                item["scheme_id"] = key
            if intent == "funding":
                item["funding"] = row["funding_pattern"]
            elif intent == "application":
                item["application"] = row["application_process"]
            else:
                item["description"] = row["description"]
            if intent == "eligibility":
                fields = {"ELIGIBLE_GROUP": "eligible_groups", "PREFERENCE_FOR": "preferred_groups",
                          "HAS_ELIGIBILITY": "eligibility"}
                item.update({field: [] for field in fields.values()})
                for edge in self.graph["relationships"]:
                    field = fields.get(edge["relationship"])
                    if edge["source"] == key and field:
                        item[field].append(self.nodes[edge["target"]]["name"])
            rows.append(item)
        return sorted(rows, key=lambda item: item["scheme"])

    def __call__(self, case):
        memory = self.memory.ConversationMemory(max_history=5)
        restore(memory, case["conversation_history"], self.db)
        question = case["question"]
        trace = {"raw": [], "selected": [], "llm_context": None}
        query = self.fixture_rows if self.offline else self.retriever.execute_query
        formatter = self.chat.format_context
        local = self.memory.local_scheme_answer
        lookup = self.memory.find_exact_scheme
        guard = self.chat.output_guardrail

        durations = dict(classification=0., database=0., generation=0.)
        event_offset = len(getattr(self, "provider_events", []))

        def timed(stage, fn, *args, **kwargs):
            started = time.perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                durations[stage] += time.perf_counter() - started

        def capture_guard(answer, records, **options):
            valid, reason = guard(answer, records, **options)
            trace["selected"] = records
            if not valid:
                trace["guardrail_reason"] = reason
            return valid, reason

        def capture_query(intent, entity):
            rows = (query(intent, entity) if self.offline else
                    timed("database", query, intent, entity))
            trace["raw"] = rows
            trace["selected"] = rows
            return rows

        def capture_lookup(question):
            start = time.perf_counter()
            match = lookup(question)
            if match:
                trace["lookup_time"] = time.perf_counter() - start
            return match

        def capture_local(question, scheme):
            trace["raw"] = trace["selected"] = [scheme]
            return local(question, scheme)

        def capture_format(records):
            context, selected = formatter(records)
            trace.update(llm_context=context, selected=selected)
            return context, selected

        def fixture_retrieve(question):
            predicted = timed("classification", local_intent, question)
            if predicted:
                return dict(status="success", **predicted, context=capture_query(**predicted))
            trace["injected"] = True
            intent, entity = case["expected_intent"], case["expected_entity"]
            if intent == "out_of_scope":
                return {"status": "blocked", "message": "Out of scope."}
            if not intent:
                raise ValueError("Unexpected fallback")
            return dict(status="success", intent=intent, entity=entity,
                        context=capture_query(intent, entity))

        def fixture_generate(question, context):
            # Source excerpt, independent of the reference answer and review edits.
            record = json.loads(context)[0]
            return "\n".join(str(v) for k, v in record.items() if k != "source" and v)

        with ExitStack() as stack:
            def replace(module, name, fn):
                stack.enter_context(patch.object(module, name, fn))

            replace(self.direct, "execute_query", capture_query)
            replace(self.retriever, "execute_query", capture_query)
            replace(self.memory, "find_exact_scheme", capture_lookup)
            replace(self.memory, "local_scheme_answer", capture_local)
            replace(self.chat, "format_context", capture_format)
            for module in (self.chat, self.memory, self.direct):
                replace(module, "output_guardrail", capture_guard)
            for module in (self.chat, self.memory, self.direct, sys.modules.get("stream_backend")):
                for name in ("record_answer", "funding_answer", "generate_list_answer", "local_scheme_answer"):
                    if hasattr(module, name):
                        def measure(*args, _fn=getattr(module, name), **kwargs):
                            return timed("generation", _fn, *args, **kwargs)
                        replace(module, name, measure)
            generate = fixture_generate if self.offline else self.chat.generate_answer
            replace(self.chat, "generate_answer", lambda *a, **kw: timed("generation", generate, *a, **kw))
            if self.offline:
                replace(self.chat, "retrieve", fixture_retrieve)
            else:
                if hasattr(self, "provider_events"):
                    stack.enter_context(provider_scope(self.provider, self.provider_events))
                else:
                    stack.enter_context(track_api(self.retriever.llm, self.api_counts))
                classify = self.retriever.extract_intent

                def capture_intent(question):
                    value = timed("classification", classify, question)
                    if isinstance(value, dict):
                        trace["classification"] = value
                    return value

                replace(self.retriever, "extract_intent", capture_intent)
            start = time.perf_counter()
            if self.streaming:
                events = self.events(self.graph_runner, self.backend, question, memory.get_current_scheme())
                result = asyncio.run(collect(events, start))
                memory.add_message(question, result.get("rewritten_question", question), result)
            else:
                result = self.memory.ask_with_memory(question, memory)
            elapsed = time.perf_counter() - start

        if result.get("status") == "error":
            raise RuntimeError("Application error")
        if result.get("retrieval_method") == "Direct Neo4j":
            trace["selected"] = [r for r in trace["raw"] if norm(r["scheme"]) == norm(result["entity"])]
        ids = set()
        for row in trace["raw"]:
            key = row.get("scheme_id") or self.keys.get(row.get("source"))
            if key:
                ids.add(key if key.startswith("Scheme:") else "Scheme:" + key)
            else:
                ids.add("unmapped:" + str(row.get("source") or row.get("scheme")))
        if self.streaming:
            durations["generation"] += sum(
                e["seconds"] for e in getattr(self, "provider_events", [])[event_offset:]
                if e["operation"] != "classification")
        classification = trace.get("classification", {})
        return dict(
            answer=result["answer"], status=result["status"],
            intent=result.get("intent") or classification.get("intent"),
            entity=result.get("entity") or classification.get("entity"),
            injected=trace.get("injected", False),
            current_scheme=memory.get_current_scheme(), memory_observed=True,
            retrieved_scheme_ids=sorted(ids), context=trace["selected"],
            llm_context=trace["llm_context"] if not self.offline else None,
            sources=[s["url"] for s in result.get("sources", [])],
            guardrails=result.get("guardrails", {}), retrieval_method=result.get("retrieval_method"),
            guardrail_reason=trace.get("guardrail_reason"),
            retrieval_time=trace.get("lookup_time", result.get("retrieval_time")),
            generation_time=durations["generation"],
            classification_time=durations["classification"],
            database_time=None if self.offline else durations["database"],
            local_processing_time=max(0.0, elapsed - sum(durations.values())),
            first_token_time=result.get("first_token_time"), total_time=elapsed
        )
