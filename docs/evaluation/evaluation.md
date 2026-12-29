# Evaluation evidence

[Project overview](../../README.md) · [Harness and review commands](../../evaluation/README.md)

## What was measured

The [reference dataset](../../evaluation/evaluation_dataset.json) contains 50 questions. There are eight scheme-detail cases, eight eligibility, seven funding, six district, five application, four beneficiary, four memory, five guardrail and three missing-information cases. EVAL_001 and EVAL_002 are approved. The remaining 48 are pending.

| Run | Case result | Mean total time | Provider requests |
|---|---:|---:|---|
| Fresh offline fixtures | 50/50 | 0.79 ms | 0 |
| Saved live, automatic selection | 50/50 | 491.5 ms | 13 Groq classifications |
| Saved live eligibility, Gemini selected | 8/8 | 225.1 ms | 0 |
| Saved streaming eligibility, Gemini selected | 3/3 | 398.3 ms | 0 |

The 50-case live run was recorded when **all 50 references were pending**. Its 13 calls used openai/gpt-oss-20b through Groq and recorded 10,867 total tokens. There were no fallback events, API errors or generation calls. Eight requests used local JSON, four used direct Neo4j, 33 were labelled Graph RAG and five had no retrieval method. The smaller eligibility runs exercise deterministic routing. They provide no evidence of Gemini generation quality.

## Scores and denominators

Cells show successful observations over eligible cases. A missing measurement does not count as a pass. Offline times reflect local fixture access and cannot predict production latency.

| Metric | Offline | Saved live | Interpretation |
|---|---:|---:|---|
| Retrieval precision | 43/43 | 43/43 | Retrieved IDs supported by the reference |
| Retrieval recall | 43/43 | 43/43 | Expected IDs present in retrieval |
| Retrieval F1 | 43/43 | 43/43 | Harmonic mean of precision and recall |
| Intent accuracy | 32/32 | 45/45 | Observed route against expected intent |
| Entity accuracy | 32/32 | 44/44 | Normalized entity against permitted names |
| Answer correctness | 42/42 | 42/42 | Applicable deterministic content checks |
| Source accuracy | 43/43 | 43/43 | Expected source URLs, independent of link accessibility |
| Guardrail accuracy | 50/50 | 50/50 | Expected validation outcomes |
| Memory accuracy | 4/4 | 4/4 | Conversation state after follow-ups |

The live median was 421.1 ms and p95 was 1.1499 seconds. The three streaming cases averaged 397.3 ms to first token. These were completed deterministic responses emitted as a single token event. Per-stage timings can overlap. The live word-overlap relevance proxy averaged 0.5861. It is diagnostic and excluded from the pass criterion.

## Why the results need context

- The offline runner uses the application with a stub retriever, local graph projections and source excerpts. Cases with injected classification contribute no intent or entity score.
- Source agreement cannot establish whether a department mapping or subsidy is current. The directory, graph and reference answers share an upstream snapshot. The [UYEGP review](../../CORRECTIONS.md) illustrates this limitation.
- The [eligibility comparison](../../evaluation/eligibility.py) preserves restrictions and percentage roles. [Funding checks](../../evaluation/financial.py) distinguish amounts, units, durations and conditions. These are domain-specific checks, not a universal factuality test.
- The source review and evaluation approval workflows are separate. A reference approved by a human does not certify a scheme's legal terms.
- Earlier model-backed runs had failures. For example, saved run `20261228T145657_321838Z` had two failed answers and one provider error. The later deterministic subset should not be interpreted as an improvement in the underlying model.

## Reproduction

```console
python -m pytest -q tests
python test_guardrails.py
python test_memory.py
python run_evaluation.py --validate-dataset
python run_evaluation.py --offline --include-pending --checkpoint-name offline-review
```

The release check recorded **219 pytest passes**, 12 standalone guardrail passes and a successful memory script. The memory script imports the configured retriever. Use the setup instructions first. Run pytest against the tests directory to avoid local connectivity utilities.

Optional live runs may incur charges. Keep different provider policies and streaming modes in separate checkpoints.

```console
python run_evaluation.py --live --provider auto --include-pending --checkpoint-name full-review
python run_evaluation.py --live --provider gemini --category eligibility --include-pending --checkpoint-name eligibility-review
python run_evaluation.py --live --provider gemini --category eligibility --streaming --limit 3 --include-pending --checkpoint-name stream-review
```

## Evidence trail

These identifiers refer to local JSON and Markdown artifacts inspected during repository preparation. Reports and checkpoints are excluded from Git because they can contain prompts, contexts and runtime details.

| Snapshot | Report identifier |
|---|---|
| Offline regression | `20261229T030217_693374Z` |
| Full live run and Coimbatore screenshot replay | `20261228T151659_884547Z` |
| Live eligibility | `20261228T150723_751553Z` |
| Streaming eligibility | `20261228T150636_086117Z` |

The district illustration uses the saved answer and source URLs with the current Streamlit renderer. Other application captures use the local services, including a live read-only Neo4j visualization. The follow-up application trace recorded memory usage and zero model calls.
