# =========================================================
# tests/test_streaming.py
# =========================================================

import asyncio
import json

import pytest

from fastapi.testclient import TestClient

from httpx_sse import ServerSentEvent

from langchain_core.language_models.fake_chat_models import (
    FakeListChatModel
)

from langgraph.config import get_stream_writer

from stream_api import make_app

from stream_graph import (
    build_graph,
    events
)

from stream_client import consume


# =========================================================
# MOCK BACKEND
# =========================================================

class Backend:

    def __init__(self):

        self.model = FakeListChatModel(
            responses=["Hi there!"]
        )

    def prepare(self, question, scheme):

        get_stream_writer()({
            "status": "Searching Neo4j"
        })

        return {

            "messages": [
                ("human", "PRIVATE")
            ]

        }

    def safe(self, text, plan):

        return "bad" not in text

    def finish(self, plan, text, elapsed):

        if not self.safe(text, plan):

            return self.block(plan)

        return {

            "answer": text,

            "status": "success"

        }

    def block(self, plan):

        return {

            "answer": "Blocked",

            "status": "output_blocked"

        }


# =========================================================
# TEST 1 - SSE EVENTS AND AUTHENTICATION
# =========================================================

def test_sse():

    with TestClient(
        make_app(Backend(), "secret")
    ) as client:

        url = "/api/chat/stream"

        response = client.post(

            url,

            json={"question": "Hi"}

        )

        assert response.status_code == 401

        client.headers["authorization"] = (
            "Bearer secret"
        )

        for question in [" ", "x" * 501]:

            response = client.post(

                url,

                json={"question": question}

            )

            assert response.status_code == 422

        response = client.post(

            url,

            json={"question": "Hi"}

        )

        assert (
            "text/event-stream"
            in response.headers["content-type"]
        )

        assert "PRIVATE" not in response.text

        items = [

            json.loads(line[6:])

            for line in response.text.splitlines()

            if line.startswith("data: ")

        ]

        assert any(

            item.get("status") == "Searching Neo4j"

            for item in items

        )

        assert any(

            item.get("source") == "updates"

            for item in items

        )

        tokens = [

            item["text"]

            for item in items

            if item["type"] == "token"

        ]

        assert tokens == list("Hi there!")

        assert items[-1]["type"] == "done"

        assert (
            items[-1]["result"]["answer"]
            == "Hi there!"
        )


# =========================================================
# TEST 2 - MID-STREAM ERROR
# =========================================================

@pytest.mark.asyncio
async def test_midstream_error():

    backend = Backend()

    backend.model = FakeListChatModel(

        responses=["Hi there!"],

        error_on_chunk_number=5

    )

    output = [

        item async for item in events(

            build_graph(backend),

            backend,

            "Question"

        )

    ]

    assert any(
        item["type"] == "token"
        for item in output
    )

    assert output[-1]["type"] == "error"

    assert not any(
        item["type"] == "done"
        for item in output
    )


# =========================================================
# TEST 3 - OUTPUT GUARDRAIL
# =========================================================

@pytest.mark.asyncio
async def test_guardrail():

    backend = Backend()

    backend.model = FakeListChatModel(
        responses=["bad answer"]
    )

    output = [

        item async for item in events(

            build_graph(backend),

            backend,

            "Question"

        )

    ]

    assert not any(
        item["type"] == "token"
        for item in output
    )

    assert (
        output[-1]["result"]["status"]
        == "output_blocked"
    )


# =========================================================
# TEST 4 - CLIENT DISCONNECT AND CLEANUP
# =========================================================

@pytest.mark.asyncio
async def test_disconnect_cancels_before_completion():

    closed = asyncio.Event()

    disconnect = asyncio.Event()

    class Paused(FakeListChatModel):

        async def _astream(
            self,
            *args,
            **kwargs
        ):

            try:

                async for chunk in super()._astream(
                    *args,
                    **kwargs
                ):

                    yield chunk

                await asyncio.Event().wait()

            finally:

                closed.set()

    backend = Backend()

    backend.model = Paused(
        responses=["Hello world"]
    )

    app = make_app(
        backend,
        "secret"
    )

    sent = False

    async def receive():

        nonlocal sent

        if not sent:

            sent = True

            return {

                "type": "http.request",

                "body": b'{"question":"test"}'

            }

        await disconnect.wait()

        return {
            "type": "http.disconnect"
        }

    async def send(message):

        if b"event: token" in message.get(
            "body",
            b""
        ):

            assert not closed.is_set()

            disconnect.set()

    scope = {

        "type": "http",

        "method": "POST",

        "path": "/api/chat/stream",

        "query_string": b"",

        "scheme": "http",

        "headers": [

            (
                b"content-type",
                b"application/json"
            ),

            (
                b"authorization",
                b"Bearer secret"
            )

        ]

    }

    await asyncio.wait_for(

        app(scope, receive, send),

        timeout=3

    )

    assert disconnect.is_set()

    await asyncio.wait_for(

        closed.wait(),

        timeout=2

    )


# =========================================================
# TEST 5 - CLIENT EVENT PROCESSING
# =========================================================

def test_client():

    frames = [

        ServerSentEvent(

            event=kind,

            data=json.dumps({

                "type": kind,

                **data

            })

        )

        for kind, data in [

            (
                "status",
                {"status": "Checking"}
            ),

            (
                "token",
                {"text": "Hi"}
            ),

            (
                "token",
                {"text": " there"}
            ),

            (
                "done",
                {
                    "result": {
                        "status": "success",
                        "answer": "Hi there"
                    }
                }
            )

        ]

    ]

    text = []

    statuses = []

    result = consume(

        frames,

        text.append,

        statuses.append

    )

    assert result["answer"] == "Hi there"

    assert text == ["Hi", "Hi there"]

    assert statuses == ["Checking"]

    interrupted = consume(

        frames[:-1],

        text.append,

        statuses.append

    )

    assert interrupted["status"] == "error"


# =========================================================
# TEST 6 - REAL HTTP SOCKET STREAMING
# =========================================================

def test_real_socket_and_memory(monkeypatch):

    import socket
    import threading
    import time

    from contextlib import closing

    import uvicorn
    import stream_client

    from stream_client import request_stream

    backend = Backend()

    backend.model = FakeListChatModel(

        responses=["One two three"],

        sleep=0.025

    )

    monkeypatch.setenv(
        "THITTAM_STREAM_KEY",
        "local-test"
    )

    with closing(socket.socket()) as sock:

        sock.bind(("127.0.0.1", 0))

        port = sock.getsockname()[1]

        monkeypatch.setattr(

            stream_client,

            "ENDPOINT",

            f"http://127.0.0.1:{port}/api/chat/stream"

        )

        server = uvicorn.Server(

            uvicorn.Config(

                make_app(
                    backend,
                    "local-test"
                ),

                log_level="error",

                ws="none"

            )

        )

        thread = threading.Thread(

            target=server.run,

            kwargs={"sockets": [sock]},

            daemon=True

        )

        thread.start()

        class Memory:

            saved = []

            def get_current_scheme(self):

                return None

            def add_message(self, *args):

                self.saved.append(args)

        try:

            for _ in range(100):

                if server.started:

                    break

                time.sleep(0.02)

            received = []

            result = request_stream(

                "Question",

                Memory(),

                lambda text: received.append(
                    (text, time.monotonic())
                ),

                lambda status: None

            )

            assert result["answer"] == "One two three"

            assert (
                received[0][1]
                < received[-1][1] - 0.05
            )

            assert len(Memory.saved) == 1

        finally:

            server.should_exit = True

            thread.join(timeout=3)


# =========================================================
# TEST 7 - STREAMLIT STREAMING AND LEGACY MODES
# =========================================================

def test_app_modes(monkeypatch):

    import sys

    from pathlib import Path
    from types import ModuleType

    from streamlit.testing.v1 import AppTest

    mock_memory = ModuleType("memory_chat")

    class Memory:

        def __init__(self, max_history):

            pass

        def get_current_scheme(self):

            return None

    mock_memory.ConversationMemory = Memory

    mock_memory.ask_with_memory = lambda q, m: {

        "status": "success",

        "answer": "Legacy"

    }

    monkeypatch.setitem(

        sys.modules,

        "memory_chat",

        mock_memory

    )

    def mock_stream(
        question,
        memory,
        text,
        status
    ):

        status("Working")

        text("Draft")

        return {

            "status": "success",

            "answer": "Streamed"

        }

    monkeypatch.setattr(

        "stream_client.request_stream",

        mock_stream

    )

    for mode, expected in [

        ("0", "Legacy"),

        ("1", "Streamed")

    ]:

        monkeypatch.setenv(

            "THITTAM_STREAMING",

            mode

        )

        app = AppTest.from_file(

            str(
                Path(__file__).resolve().parents[1]
                / "app.py"
            )

        ).run()

        app.chat_input[0].set_value(
            "Test"
        ).run()

        assert not app.exception

        assert (

            app.session_state.guide_history[-1][1]["answer"]

            == expected

        )


# =========================================================
# TEST 8 - NON-LLM RESPONSES
# =========================================================

@pytest.mark.asyncio
async def test_non_llm_result():

    class Local(Backend):

        def prepare(self, question, scheme):

            return {

                "result": {

                    "status": "success",

                    "answer": "₹300\\nper farmer".replace(
                        "\\n",
                        "\n"
                    )

                }

            }

    backend = Local()

    output = [

        item async for item in events(

            build_graph(backend),

            backend,

            "Question"

        )

    ]

    tokens = [

        item["text"]

        for item in output

        if item["type"] == "token"

    ]

    assert tokens == ["₹300\nper farmer"]

    assert output[-1]["type"] == "done"


# =========================================================
# TEST 9 - PROJECT BACKEND ADAPTER
# =========================================================

@pytest.mark.asyncio
async def test_project_adapter(monkeypatch):

    import sys
    import runpy

    from pathlib import Path

    from types import SimpleNamespace as NS

    model = FakeListChatModel(

        responses=["Grant of ₹300."]

    )

    def retrieve(question):

        return {

            "status": "success",

            "intent": "funding",

            "entity": "Training to Farmers",

            "context": [

                {

                    "scheme": "Training to Farmers",

                    "funding": "₹300"

                }

            ]

        }

    fake_modules = {

        "retriever": NS(

            llm=model,

            retrieve=retrieve

        ),

        "chatbot": NS(

            SYSTEM_PROMPT="internal",

            format_context=lambda rows: (
                str(rows),
                rows
            ),

            extract_sources=lambda rows: []

        ),

        "memory_chat": NS(

            ConversationMemory=lambda **kw: NS(),

            detect_followup=lambda q: None,

            rewrite_question=lambda q, m: q,

            find_exact_scheme=lambda q: None

        ),

        "guardrails": NS(

            input_guardrail=lambda q: (
                q != "blocked",
                "Rejected"
            ),

            retrieval_guardrail=lambda r: (
                True,
                ""
            ),

            output_guardrail=lambda a, r: (
                True,
                ""
            )

        )

    }

    for name, module in fake_modules.items():

        monkeypatch.setitem(

            sys.modules,

            name,

            module

        )

    backend_path = (

        Path(__file__).resolve().parents[1]

        / "stream_backend.py"

    )

    adapter = runpy.run_path(
        str(backend_path)
    )["Thittam"]()

    graph = build_graph(adapter)

    blocked = [

        item async for item in events(

            graph,

            adapter,

            "blocked"

        )

    ]

    assert (
        blocked[-1]["result"]["status"]
        == "blocked"
    )

    assert all(

        item["type"] != "token"

        for item in blocked

    )

    items = [

        item async for item in events(

            graph,

            adapter,

            "Explain how to calculate the training subsidy?"

        )

    ]

    assert any(

        "Neo4j" in item.get("status", "")

        for item in items

    )

    assert (

        items[-1]["result"]["answer"]

        == "Grant of ₹300."

    )

    assert (

        items[-1]["result"]["guardrails"]["output"]

        == "PASSED"

    )
