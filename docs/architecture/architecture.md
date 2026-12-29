# THITTAM architecture

[System overview](../../README.md#architecture) · [Evaluation evidence](../evaluation/evaluation.md)

The standard path calls Python directly from Streamlit. Streaming moves lookup and generation into FastAPI. Both use the same catalogue, graph queries and provider adapter. The diagrams separate decisions that can occur in a single request.

## Graph RAG retrieval

```mermaid
flowchart TD
    Q[Question after memory resolution] --> V{Input accepted?}
    V -->|No| Stop[Return safe response]
    V -->|Yes| C[Extract intent and entity]
    C --> A{Supported intent and valid entity?}
    A -->|No| Stop
    A -->|Yes| R[Bind entity to a fixed Cypher template]
    R --> N[(Neo4j)]
    N --> G{Retrieved records valid?}
    G -->|No| Stop
    G -->|Yes| S[Select exact match or handle list and ambiguity]
    S --> F[Python formatter or bounded model context]
    F --> O[Check output and attach official sources]
```

[retriever.py](../../retriever.py) stores Cypher templates. A classifier provides values, never executable query text. [chatbot.py](../../chatbot.py) limits model context by record count and character budget. Full lists use Python formatting and scheme identity checks.

## Knowledge graph data model

All nodes carry the additional label `TNSchemeKG`. A shared ID namespace lets the importer merge repeated nodes across extracted records. Each stored relationship also carries scheme ID and source URL properties.

```mermaid
flowchart LR
    D[Department] -->|OFFERS| S[Scheme]
    S -->|BENEFITS| B[Beneficiary]
    S -->|ELIGIBLE_GROUP| B
    S -->|PREFERENCE_FOR| B
    S -->|HAS_FUNDING| F[Funding]
    S -->|HAS_ELIGIBILITY| E[Eligibility]
    S -->|AVAILABLE_IN| L[District]
    S -->|SPONSORED_BY| P[Sponsor]
    S -->|PROVIDES| T[Benefit]
```

[Graph storage](../../graph_storage.py) validates labels and relationship types before import. A read-only beneficiary query keeps membership and preference distinct:

```cypher
MATCH (s:TNSchemeKG:Scheme)
      -[r:BENEFITS|ELIGIBLE_GROUP|PREFERENCE_FOR]->
      (b:TNSchemeKG:Beneficiary)
WHERE toLower(b.name) CONTAINS toLower($entity)
RETURN s.id AS scheme_id, s.name AS scheme,
       collect(DISTINCT {beneficiary: b.name, relationship: type(r)}) AS beneficiaries,
       s.description AS description, s.source_url AS source
ORDER BY scheme
```

[The interactive graph](../../scheme_graph.py) resolves an official source ID from the answer, reads adjacent nodes in either direction and preserves the stored direction for display. It fetches at most 13 rows to detect truncation and renders up to 12 relationships. A graph fetched later reflects the database at first expansion. The session caches that view by answer and scheme.

## Deterministic and model routing

```mermaid
flowchart TD
    A[Validated question] --> B{Unique local details match?}
    B -->|Yes| J[Read clean JSON]
    B -->|No| C{Recognized follow-up?}
    C -->|No| E{Canonical intent template?}
    C -->|No active scheme| H[Ask for clarification]
    C -->|Active scheme| D[Direct Neo4j lookup]
    E -->|No| M[Model classification]
    E -->|Yes| N[Parameterized graph retrieval]
    M --> N
    N --> F{Can Python answer?}
    F -->|Yes| P[Format supported records]
    F -->|Synthesis required| L[Generate from selected context]
    D --> P
    J --> P
    L --> V[Output guardrail]
    P --> V
```

[Conversation memory](../../memory_chat.py) tracks the current scheme and up to five turns in the UI. [Canonical routing](../../scheme_routing.py) checks unique names and exact templates. Deterministic formatting does not imply that classification was free. Inspect the call count separately.

## Provider fallback

```mermaid
flowchart TD
    A[Classification or generation] --> B{Provider policy}
    B -->|Explicit| X[Selected provider only]
    B -->|Auto| G{Groq configured and available?}
    G -->|Yes| R[Groq request]
    G -->|No| S{Gemini available?}
    R -->|Success| O[Return response]
    R -->|Failure| T{Transient and no text emitted?}
    T -->|Yes| S
    T -->|No| E[Sanitized failure]
    S -->|Yes| V[Gemini request]
    S -->|No| E
    V -->|Success| O
    V -->|Failure| E
    X -->|Success| O
    X -->|Failure| E
```

[Provider implementation](../../llm_provider.py) handles timeouts, connection failures, rate limits and selected server errors. Retry hints drive process-local cooldowns. Authentication and invalid-response failures stop the request. The evaluation CLI has a separate bounded rate-limit retry policy. Provider selection is request-scoped during live evaluation.

## Streaming response pipeline

```mermaid
sequenceDiagram
    participant UI as Streamlit
    participant API as FastAPI
    participant G as LangGraph
    participant M as Provider
    UI->>API: POST /api/chat/stream with question and active scheme
    API->>API: Validate bearer secret
    API->>G: Start lookup node
    G-->>API: Progress and response plan
    API-->>UI: SSE status
    alt Completed Python response
        G-->>API: Answer node returns prepared result
    else Model synthesis
        G->>M: Selected records and question
        M-->>G: Chunks
        G-->>API: Draft events and final checks
    end
    API-->>UI: Token events and done or error
    UI->>UI: Reconcile draft and update completed conversation
```

[stream_graph.py](../../stream_graph.py) compiles the lookup and answer nodes. [stream_api.py](../../stream_api.py) sends events through a bounded queue. [stream_client.py](../../stream_client.py) handles the completed result or interruption. Draft text can be visible before final validation. The completed response is authoritative for the UI.

## Evaluation workflow

```mermaid
flowchart LR
    D[Reference cases and review status] --> R{Run mode}
    R -->|Offline| F[Local fixture projections]
    R -->|Live| L[Application and Neo4j]
    R -->|Live streaming| S[LangGraph events]
    F --> C[Capture observed output and metadata]
    L --> C
    S --> C
    C --> P[Per-case scoring and checkpoints]
    P --> O[JSON CSV and Markdown reports]
    H[Saved results] -->|Rescore without inference| O
```

The offline adapter substitutes fixture projections for Neo4j and can inject expected classification when a local route is unavailable. Injected classification is excluded from intent and entity scores. See the [evaluation guide](../../evaluation/README.md) for commands and review controls.
