# <img src="docs/images/thittam.svg" width="38" alt="திட்டம்"> THITTAM — AI-Powered Government Scheme Assistant

A conversational Graph RAG application for discovering Tamil Nadu government schemes using natural language, knowledge graphs and source-backed responses.

Ask who qualifies, how much support a scheme offers and where to apply. Follow up without repeating the scheme name, inspect the records behind the answer and open the government source.

![Python](https://img.shields.io/badge/Python-3.11-285477) ![Neo4j](https://img.shields.io/badge/Neo4j-Cypher-185C49) ![LangGraph](https://img.shields.io/badge/LangGraph-workflow-185C49) ![FastAPI](https://img.shields.io/badge/FastAPI-SSE-146950) ![Streamlit](https://img.shields.io/badge/Streamlit-UI-9B432E) ![Groq](https://img.shields.io/badge/Groq-primary-874820) ![Google Gemini](https://img.shields.io/badge/Google_Gemini-fallback-415A89)

![THITTAM homepage with scheme search and five suggested questions](docs/images/homepage.png)

## Project highlights

| Capability | Evidence |
|---|---|
| Scheme discovery | 53 government scheme records across 157 graph nodes and 440 relationships |
| Response routing | Local JSON, direct Neo4j lookups and Graph RAG with optional model generation |
| Conversation | Session memory, follow-up actions and server-sent events |
| Inspectability | Clickable sources, response timings, guardrail results and an interactive graph |
| Regression suite | 219 pytest tests passed, plus 12 standalone guardrail checks |
| Evaluation | 50/50 offline cases passed. Two references have human approval. [See coverage and live results](docs/evaluation/evaluation.md) |

## Contents

[Problem](#problem) · [Application preview](#application-preview) · [Features](#features) · [Stack](#stack) · [Architecture](#architecture) · [How it works](#how-it-works) · [Graph design](#graph-design) · [Data pipeline](#data-pipeline) · [Engineering challenges](#engineering-challenges) · [Evaluation](#evaluation) · [Project structure](#project-structure) · [Setup](#setup) · [Example questions](#example-questions) · [Trade-offs](#trade-offs) · [Limitations](#limitations) · [Author](#author)

## Problem

A person may know their district or occupation but have no idea which scheme to search for. Even after finding a scheme, a percentage in its description could refer to a group allocation, a subsidy rate or a spending limit. THITTAM connects search results to eligibility text, financial terms and application instructions, with a link back to the original record.

## Application preview

### Scheme discovery and information

“Explain Training to Farmers” selects one exact local record. The answer keeps the assistance amount, duration, district restrictions and application offices together.

![Training to Farmers with the full district list, financial assistance and official source](docs/images/scheme-details.png)

### Context-aware conversations

After selecting Training to Farmers, the user asks “Who is eligible?”, “What is the subsidy?” and “How can I apply?” The runtime trace for the last turn reported **Conversation memory · Yes**, **Direct Neo4j** and **zero model calls**.

![Follow-up questions resolved against the selected scheme](docs/images/conversation-memory.png)

### Interactive knowledge graph

Open **Show technical details → Answer details → Show relationships**. Select a scheme from that answer, drag nodes, zoom, or choose an edge to inspect its endpoints. The view shows up to 12 actual one-hop relationships. The full district list can be longer.

![Live Neo4j graph for Training to Farmers with the BENEFITS connection selected](docs/images/knowledge-graph.png)

### Technical insights and guardrails

This eligibility request used a graph query and Python formatting. The model fields show N/A because neither provider was called. Timings belong to this individual request.

![Retrieval overview, performance, model usage and validation results](docs/images/technical-insights.png)

<details>
<summary><strong>District-based scheme discovery</strong></summary>

A Coimbatore search returned five schemes. This screenshot replays the original answer and matching source links from the saved live evaluation through the current UI. No new provider request was made for the capture.

![Coimbatore scheme list with five official sources](docs/images/district-search.png)

</details>

<details>
<summary><strong>Searchable scheme directory</strong></summary>

Filter by name, switch schemes or revisit a recent selection. Opening the menu covers the current scheme, so both states are shown.

<img src="docs/images/scheme-directory.png" width="390" alt="Searchable directory with 53 schemes"> <img src="docs/images/directory-context.png" width="245" alt="Selected scheme and recently viewed records">

</details>

<details>
<summary><strong>Mobile experience</strong></summary>

<img src="docs/images/mobile-view.png" width="320" alt="THITTAM at a 390 by 844 mobile viewport">

</details>

## Features

- **Natural language retrieval.** Resolve an intent and entity, then execute a parameterized query from a fixed Cypher catalogue.
- **Deterministic responses.** Exact names, direct follow-ups, scheme lists and supported financial or eligibility records can bypass model generation.
- **Provider fallback.** Groq handles primary requests. Gemini can take over on eligible temporary errors before any model text has streamed.
- **Verification.** Input checks, retrieval validation, numeric support checks and scheme-list verification run at different stages. Source buttons come from records.
- **Developer tools.** Inspect request timings, token and call counts when available, sanitized metadata and a response-specific graph. Run fixture or live evaluations with separate checkpoints.

## Stack

| Component | Technology | Purpose |
|---|---|---|
| Application | Python 3.11, Streamlit | Session state, directory, chat and technical details |
| Streaming | FastAPI, Uvicorn, LangGraph, SSE | Orchestrate lookup and answer nodes and deliver progress and text |
| Retrieval | Neo4j Python driver, Cypher | Traverse typed relationships using query parameters |
| Models | LangChain ChatGroq, Google Gen AI SDK | Classification and grounded text generation when required |
| Visualization | [Cytoscape.js](ui_assets/LICENSE) | Locally bundled interactive graph |
| Collection and audit | Playwright, Beautiful Soup, Requests | Inspect portal pages, extract fields and check sources |
| Testing | pytest, Streamlit AppTest | Offline regressions, UI and streaming tests |

## Architecture

```mermaid
flowchart TD
    UI[Streamlit and session memory] -->|Standard| M[Python conversation handler]
    UI -->|Streaming| API[FastAPI and LangGraph]
    M --> R[Input checks and intent routing]
    API --> R
    R -->|Exact details| J[(Local JSON)]
    R -->|Direct or canonical lookup| N[(Neo4j)]
    R -->|Ambiguous request| C[Groq or Gemini classification]
    C -->|Validated intent and entity| N
    J --> F[Python formatting]
    N --> F
    N -->|Synthesis required| P[Groq or Gemini generation]
    F --> G[Output checks and record sources]
    P -->|Generated answer| G
    G --> A[Streamlit answer and technical details]
    A -.->|Optional read| V[Neo4j relationship viewer]
```

[Six detailed diagrams and implementation notes](docs/architecture/architecture.md)

## How it works

For **Who is eligible for Training to Farmers?**

1. Check the input and resolve any follow-up against the current session.
2. Match the question template and unique canonical scheme name locally.
3. Use the eligibility query to retrieve the description, eligible groups, preferences, restrictions and source URL.
4. Prefer the exact scheme. If the description covers the structured evidence and agrees with the local record, Python can return it directly. Other cases may require a bounded model context or clarification.
5. Validate the response, attach record-derived sources and update session memory. The streaming client reconciles the draft with the final result.

An exact **Explain** request takes the local JSON route. A short follow-up about the active scheme can use direct Neo4j retrieval. An unrecognized question may require a model for classification even if Python formats the final answer.

## Graph design

Every imported node carries the `TNSchemeKG` label. A department **OFFERS** a scheme. That scheme can point to beneficiaries, preferences, eligibility conditions, sponsors, benefits, financial terms and districts. A district search and a beneficiary search can therefore start from different facts and converge on the same scheme ID.

Read-only district query from [retriever.py](retriever.py), with `$entity` bound by the driver:

```cypher
MATCH (s:TNSchemeKG:Scheme)-[:AVAILABLE_IN]->(d:TNSchemeKG:District)
WHERE toLower(d.name) = toLower($entity)
RETURN DISTINCT s.name AS scheme, d.name AS district,
       s.description AS description, s.source_url AS source
ORDER BY scheme
```

[All node labels, relationships and a second query](docs/architecture/architecture.md#knowledge-graph-data-model)

## Data pipeline

1. [Inspect the portal](scraper.py) and [extract directory links](extract_links.py) from the [Tamil Nadu schemes directory](https://www.tn.gov.in/scheme_list.php?dep_id=Mg==).
2. [Collect scheme pages](scrape_schemes.py), retain original IDs and source URLs, then [normalize labelled fields](cleaner.py).
3. [Extract and validate entities](entity_extraction.py) against descriptions. [Batch processing](batch_extraction.py) fingerprints inputs, checkpoints extraction and merges records into the graph snapshot.
4. [Import the snapshot](graph_storage.py) into Neo4j. [Audit the copies](data_audit/README.md) and independently review [proposed corrections](CORRECTIONS.md).

The snapshots are sufficient for setup. Recollection depends on portal access and extraction may consume Groq credits. The source material belongs to its respective rights holders. [Data provenance and reuse notes](docs/data.md)

## Engineering challenges

| Challenge | Root cause | Solution | Outcome |
|---|---|---|---|
| Spurious rupee amounts | The end of “Farmers” could match “rs” before a list number | Bound alphabetic currency markers and compare decimal amounts | List numbering stays separate from money |
| Unsupported percentage claims | The same percentage can describe a group share or an individual benefit | Preserve source wording and compare roles in eligibility evaluation | A changed financial meaning can fail even when the number matches |
| Eligibility false negatives | Markdown and introductory sentences changed literal comparisons | Normalize narrowly defined headings and grammar before comparing conditions | Equivalent wording can pass while restrictions remain testable |
| Unnecessary model calls | Classification and generation were both possible for exact questions | Match canonical names and format complete records in Python | The eligibility example above makes zero provider calls |
| Rate limits and interrupted streams | A provider can fail before or after text is emitted | Respect cooldowns and restrict fallback to the start of a stream | No concatenation of partial answers from two providers |
| Graph driver compatibility | A timed Neo4j Query object was passed to a transaction API that rejected it | Use a read-mode session with session.run and a parameterized limit | The browser graph loads bounded results |

## Evaluation

| Run | Result | Interpretation |
|---|---:|---|
| pytest | 219 passed | Regression suite under `tests/` |
| Standalone guardrails | 12 passed | Additional scripted checks |
| Offline fixtures | 50/50 | 2 approved references and 48 pending |
| Saved live run | 50/50 | Provisional. 13 classification calls and no model generation |
| Saved live eligibility | 8/8 | Deterministic answers, zero model calls |
| Saved streaming eligibility | 3/3 | Deterministic stream delivery, zero model calls |

These checks measure agreement with a small, partly shared reference dataset. They cannot establish current government policy or production accuracy. [Metrics, denominators, latency and limitations](docs/evaluation/evaluation.md)

## Project structure

```text
app.py, guide_ui.py, ui_assets/       Streamlit and local graph assets
stream_api.py, stream_client.py       FastAPI and SSE transport
stream_graph.py, stream_backend.py    LangGraph workflow
memory_chat.py, scheme_routing.py     Session context and canonical matching
retriever.py, direct_retrieval.py     Parameterized Neo4j lookups
chatbot.py, funding.py, guardrails.py Answer generation and verification
llm_provider.py, rate_limits.py       Provider policy and cooldowns
scheme_graph.py, response_insights.py Visualization and telemetry
data/, data_audit/                   Snapshots, provenance and audit
evaluation/, tests/                  Evaluation harness and regressions
docs/                                Architecture, evidence and screenshots
```

## Setup

Use Git, Python **3.11** (tested on Windows) and a running Neo4j database. Use a dedicated empty database for the import. The offline fixture evaluation can run without Neo4j or provider credentials. The standalone memory script imports the configured retriever.

### 1. Clone and create a virtual environment

**PowerShell**

```powershell
git clone https://github.com/vikash-2306/thittam-graph-rag.git
Set-Location thittam-graph-rag
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

**Windows CMD**

```bat
git clone https://github.com/vikash-2306/thittam-graph-rag.git
cd thittam-graph-rag
py -3.11 -m venv .venv
.venv\Scripts\activate.bat
python -m pip install -r requirements.txt
copy .env.example .env
```

Copy the example only on first setup. If PowerShell blocks activation, run `.venv\Scripts\python.exe` in place of `python`. The full requirements include streaming and evaluation dependencies.

### 2. Configure the local environment

Edit the ignored `.env` using [the example](.env.example).

| Variables | Configuration |
|---|---|
| `NEO4J_URI`, `NEO4J_USERNAME`, `NEO4J_PASSWORD` | Use the Bolt URI and credentials for the target database. The driver uses the user's default database. |
| `GROQ_API_KEY`, `GEMINI_API_KEY` | Leave blank for deterministic-only exploration. Set both for automatic fallback. Provider calls may incur charges. |
| `GROQ_MODEL`, `GEMINI_MODEL` | Configurable model IDs. Check availability for your account. |
| `THITTAM_STREAMING` | Use `1` for streaming or `0` to run Streamlit without the API process. |
| `THITTAM_STREAM_KEY` | Set the same random secret for FastAPI and Streamlit. Generate locally with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. |

### 3. Load the graph

Start a local Neo4j instance and confirm its Bolt address. The repository contains the cleaned directory and graph JSON. Run the following commands from the project root in either shell.

```console
python run_evaluation.py --validate-dataset
python graph_storage.py
```

The second command **writes to Neo4j**. It creates a uniqueness constraint and merges nodes and relationships. Use an account with schema and write privileges for import. Verify the reported counts against 157 nodes and 440 relationships. The app only needs read access for lookups.

### 4. Start the services

Activate the same environment in two terminals. In the first, run:

```console
python -m uvicorn stream_api:create_app --factory --host 127.0.0.1 --port 8787
```

Check [API health](http://127.0.0.1:8787/health). In the second terminal, run:

```console
python -m streamlit run app.py --server.port 8528
```

Open [THITTAM](http://localhost:8528) and try **Explain Training to Farmers**. For non-streaming mode, only the second terminal is needed.

### 5. Run tests and evaluation

The pytest suite and fixture evaluation use local data and mocks. The separate memory script expects Neo4j settings in the environment. It exercises the conversation state without issuing graph queries.

```console
python -m pytest -q tests
python test_guardrails.py
python test_memory.py
python run_evaluation.py --offline --include-pending
```

Optional live evaluation requires Neo4j and may send questions and context to external providers. Run only with an appropriate API budget.

```console
python run_evaluation.py --live --provider auto --include-pending --checkpoint-name portfolio
```

## Example questions

| Goal | Question |
|---|---|
| Details | Explain Training to Farmers |
| Eligibility | Who is eligible for Training to Farmers? |
| Funding | What is the subsidy for Farmers Training? |
| District | What schemes are available in Coimbatore? |
| Beneficiary | What schemes are available for farmers? |
| Application | How do I apply for Training to Farmers? |
| Follow-up | After selecting a scheme, ask “What is the subsidy?” |

## Trade-offs

Neo4j makes relationships inspectable, but a missing edge can hide a scheme. Exact matching avoids model calls for known names, but ambiguous names still need clarification. Provider fallback improves availability for temporary failures and increases the number of services that may process a request. Financial checks catch unsupported values, but a supported number can still be assigned the wrong meaning. The evaluation suite checks specific relationships between facts and complements runtime checks.

## Limitations

THITTAM is an independent educational prototype and is not affiliated with the Government of Tamil Nadu. The 53-record snapshot covers a subset of schemes. Some records omit application steps or funding, and some department mappings and eligibility rules require review. Two correction proposals for UYEGP remain pending. External services can be unavailable or rate-limited. Avoid entering personal information. Confirm current terms, deadlines and eligibility with the responsible government department before applying.

## Author

**Sri Vikash S** · [github.com/vikash-2306](https://github.com/vikash-2306)
