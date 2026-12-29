"""THITTAM UI regression checks with no remote database or model calls."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from streamlit.testing.v1 import AppTest

from llm_provider import _observations
from response_insights import metadata, observe, measure
from scheme_graph import fetch, document, LIMIT

ROOT = Path(__file__).resolve().parents[1]


def test_metrics_are_scoped_and_allowlisted():
    @measure("database_time")
    def lookup():
        return {"status": "success", "retrieval_method": "Graph RAG"}

    with observe() as finish:
        _observations.get().extend([
            dict(operation="generation", provider="groq", model="primary", fallback=False, status="error"),
            dict(operation="generation", provider="gemini", model="secondary", fallback=True,
                 status="success", total_tokens=100)])
        result = finish(lookup())
    data = metadata(dict(result, entity="private", api_key="private", rewritten_question="private"), set())
    assert "private" not in json.dumps(data)
    assert data["database_time"] >= 0 and data["classification_time"] is None
    assert data["provider"] == "Gemini" and data["model"] == "secondary"
    assert data["total_tokens"] is None and data["fallback_count"] == 1
    assert data["llm_calls"] == 2 and data["deterministic"] is False
    with observe() as finish:
        assert finish({"status": "success"})["deterministic"] is None
    with observe() as finish:
        local = finish({"status": "success", "retrieval_method": "Local JSON"})
    assert local["deterministic"] and local["llm_calls"] == 0 and not local["models_used"]


def test_bounded_read_only_graph():
    driver = MagicMock()
    session = driver.session.return_value.__enter__.return_value
    def row(i):
        return SimpleNamespace(data=lambda: dict(scheme="Sample", id=f"Department:{i}",
            outgoing=False, rel="OFFERS", labels=["Department"], name="</script><script>bad()"))
    session.run.return_value = [row(i) for i in range(20)]
    graph = fetch(driver, "Scheme:abc")
    driver.session.assert_called_once_with(default_access_mode="READ")
    q = session.run.call_args
    assert "MATCH" in str(q.args[0]) and "$id" in str(q.args[0]) and "abc" not in str(q.args[0])
    assert q.kwargs["id"] == "Scheme:abc" and q.kwargs["limit"] == LIMIT + 1
    assert len(graph["nodes"]) == LIMIT + 1 and graph["limited"]
    assert graph["edges"][0] == {"source": "1", "target": "0", "label": "OFFERS"}
    assert "</script><script>bad()" not in document(graph)
    session.run.return_value = []
    assert not fetch(driver, "Scheme:empty")["edges"]


@pytest.mark.parametrize("stream", [False, True])
def test_guide_actions(monkeypatch, stream):
    class Memory:
        def __init__(self, max_history):
            self.clear()

        def get_current_scheme(self):
            return self.current

        def clear(self):
            self.current = None

    def fake(q, memory):
        used = bool(memory.current)
        memory.current = "Training to Farmers"
        intent = "eligibility" if "eligible" in q else "funding" if "subsidy" in q else "scheme_details"
        return dict(status="success", intent=intent, entity=memory.current,
                    sources=[dict(scheme=memory.current, url="https://www.tn.gov.in/scheme_details.php?id=MTU2Ng==")],
                    answer=("**Training to Farmers**\n\nRs.300 per farmer for 2 days.\n"
                            "Available in the Districts of Coimbatore, Erode, Theni, Dindigul, "
                            "Vellore, Salem, Trichy, Madurai and Thoothukudi. Preference will be given to farmers."),
                    retrieval_method="Local JSON", memory_used=used)

    def fake_stream(q, m, draft, status):
        status("Reading")
        result = fake(q, m)
        draft(result["answer"])
        return result

    monkeypatch.setitem(sys.modules, "memory_chat",
                        SimpleNamespace(ConversationMemory=Memory, ask_with_memory=fake))
    monkeypatch.setitem(sys.modules, "retriever", SimpleNamespace(driver=MagicMock()))
    monkeypatch.setenv("THITTAM_STREAMING", str(int(stream)))
    monkeypatch.setattr("stream_client.request_stream", fake_stream)
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=10).run()
    def button(label):
        return next(b for b in at.button if b.label == label)
    assert not at.exception
    button("Explain Training to Farmers").click().run()
    rendered = " ".join(x.proto.body for x in at.get("html"))
    assert "View all districts" in rendered and "Thoothukudi" in rendered
    assert "Rs.300 per farmer for 2 days." in rendered and "Preference will be given" in rendered
    at.toggle[0].set_value(True).run()
    assert at.expander[0].label == "Answer details"
    at.toggle(key="show_graph_0").set_value(True).run()
    assert any("No supported relationships" in c.value for c in at.caption)
    at.toggle(key="raw_0").set_value(True).run()
    assert len(at.json) == 1
    button("Eligibility").click().run()
    assert not any(b.label == "Eligibility" for b in at.button)
    button("Funding").click().run()
    assert not any(b.label == "Funding" for b in at.button)
    assert at.session_state.guide_history[-1][1]["memory_used"]
    button("New conversation").click().run()
    assert not at.session_state.guide_history and not at.session_state.answer_graphs
    at.selectbox(key="picker").select("Training to Farmers").run()
    assert at.session_state.guide_history[0][0] == "Explain Training to Farmers"
    assert not at.exception
