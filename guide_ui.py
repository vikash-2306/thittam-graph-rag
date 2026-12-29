"""Presentation-only helpers. Graph reads are explicit and scoped to one answer."""
from html import escape
import json
from pathlib import Path

import streamlit as st

from guardrails import official_scheme_id
from response_insights import metadata
from scheme_graph import COLORS, document, fetch


@st.cache_data(show_spinner=False)
def public_entities():
    # Only public catalogue labels are eligible for diagnostics.
    data = json.loads((Path(__file__).parent / "data/clean_schemes.json").read_text(encoding="utf8"))
    return {v for row in data for v in (row.get("scheme_name"), row.get("department"),
                                       row.get("beneficiaries")) if v}


def display(value, timing=False):
    if value is None:
        return "N/A"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if timing:
        return f"{value * 1000:.1f} ms" if value < 1 else f"{value:.2f} s"
    return escape(str(value).replace("_", " "))


def section(title, items, timing=False, badges=False):
    fields = []
    for name, value in items:
        badge = ""
        if badges or name == "Response status":
            badge = "pass" if value in ("PASSED", "success") else "fail" if value in (
                "FAILED", "error", "blocked", "output_blocked") else "unknown"
        fields.append(f'<div><dt>{name}</dt><dd><span class="{badge}">{display(value,timing)}</span></dd></div>')
    return f'<section><h4>{title}</h4><dl>{"".join(fields)}</dl></section>'


def show_graph(sources, index):
    schemes = {official_scheme_id(s.get("url")): s["scheme"] for s in sources if s.get("scheme")}
    schemes.pop(None, None)
    st.markdown("**Knowledge graph**")
    if not schemes:
        st.caption("No linked scheme record is available for this answer.")
        return
    sid = next(iter(schemes))
    if len(schemes) > 1:
        sid = st.selectbox("Scheme from this answer", list(schemes), format_func=schemes.get,
                           key=f"graph_choice_{index}")
    if not st.toggle("Show relationships", key=f"show_graph_{index}"):
        return
    cache = st.session_state.setdefault("answer_graphs", {})
    key = (index, sid)
    if key not in cache:
        try:
            from retriever import driver
            with st.spinner("Reading linked records…"):
                cache[key] = fetch(driver, sid)
        except Exception:
            st.caption("Graph unavailable. The answer and source links are still available.")
            return
    graph = cache[key]
    if not graph["edges"]:
        st.caption("No supported relationships found for this scheme.")
        return
    kinds = dict.fromkeys(n["kind"] for n in graph["nodes"])
    st.html('<div class="legend">' + "".join(
        f'<span><i style="background:{COLORS[k]}"></i>{k}</span>' for k in kinds) + "</div>")
    if hasattr(st, "iframe"):
        st.iframe(document(graph), height=484, alt="Interactive Neo4j relationships")
    else:
        st.components.v1.html(document(graph), height=484, tab_index=0)
    if graph["limited"]:
        st.caption("Showing a limited selection of up to 12 relationships.")


def details(result, sources, index, catalog):
    try:
        allowed = public_entities() | set(catalog)
    except (OSError, ValueError):
        allowed = set(catalog)
    entity = result.get("entity")
    if result.get("intent") == "district" and isinstance(entity, str) and entity.isalpha() and len(entity) < 36:
        # Only expose district names backed by a successful graph lookup.
        if result.get("status") == "success" and sources and result.get("total_records"):
            allowed.add(entity)
    data = metadata(result, allowed)
    with st.expander("Answer details"):
        overview = section("Retrieval overview", [
            ("Response status", data["status"]), ("Detected intent", data["intent"]),
            ("Extracted entity", data["entity"]), ("Retrieval method", data["retrieval_method"]),
            ("Total records", data["total_records"]), ("Context records", data["context_records"]),
            ("Conversation memory", data["memory_used"])])
        timings = section("Performance", [(label, data[k+"_time"]) for k, label in (
            ("classification", "Classification"), ("database", "Database"), ("retrieval", "Retrieval"),
            ("generation", "Generation"), ("total", "Total response"), ("first_token", "First token"))], timing=True)
        usage = section("LLM usage", [("Provider", data["provider"]), ("Model", data["model"]),
            ("API calls", data["llm_calls"]), ("Total tokens", data["total_tokens"]),
            ("Fallback events", data["fallback_count"]), ("Deterministic", data["deterministic"])])
        checks = section("Guardrail verification", [(k.title()+" validation", v)
                         for k, v in data["guardrails"].items()], badges=True)
        st.html(f'<div class="insights">{overview}{timings}{usage}{checks}</div>')
        show_graph(sources, index)
        if st.toggle("View raw JSON", key=f"raw_{index}"):
            st.json(data)
