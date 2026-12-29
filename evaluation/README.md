# Evaluating Thittam

Retrieval-augmented generation (RAG) first looks up records, then uses those records to answer. A good answer can hide a bad search. A correct search can also produce a wrong answer. This tool checks the two steps separately. Guardrails run during a conversation to prevent unsafe output. Evaluation compares many completed examples with references to find patterns and regressions.

## Setup in PowerShell

Run from the project root. The existing Python 3.11 virtual environment already contains the application dependencies. No model download, evaluation service or extra paid API is needed.

```powershell
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements-evaluation.txt
python run_evaluation.py --validate-dataset
python run_evaluation.py --offline --include-pending
```

If activation is disabled, replace python with .\venv\Scripts\python.exe. A fresh environment also needs the existing application packages from requirements.txt for live use and requirements-stream.txt for streaming tests.

## Model providers

The app reads GROQ_API_KEY and GEMINI_API_KEY from the project's .env. Optional
GROQ_MODEL and GEMINI_MODEL select the models. Defaults are openai/gpt-oss-20b
and gemini-3.1-flash-lite. Restart the Streamlit and API processes after changing
settings. Never commit .env or include credentials in reports.

The app and --provider auto try Groq first. Timeouts, rate limits and temporary
service failures allow Gemini to handle the same request. This can send the
question and retrieved public context to Google. Authentication failures,
invalid requests and safety rejections stop the operation. Once a stream has
emitted text, an interruption ends it without storing or joining partial answers.
Cooldowns are local to each process. Explicit --provider gemini and --provider
groq never switch. Local JSON and direct lookups can still use zero model calls.

Use python test_gemini.py only when ready for one real Gemini request.
For a live comparison, use a category that exercises the model.

```powershell
python run_evaluation.py --live --provider groq --category eligibility --include-pending --limit 1
python run_evaluation.py --live --provider gemini --category eligibility --include-pending --limit 1
python run_evaluation.py --live --provider auto --streaming --category eligibility --include-pending --limit 1
```

Live checkpoint filenames now include the provider policy. Resume with the
same policy and options. Legacy checkpoint files are left intact. The JSON
and CSV include per-call provider, model, status, latency and reported token
usage. Missing token counts remain unavailable. A fallback counts each Gemini
call under auto, including while Groq is cooling down. The summary lists
measured token coverage separately for each model.

## Review references before drawing conclusions

The bundled 50 cases come from data/clean_schemes.json and data/knowledge_graph.json. The builder checks scheme IDs, names and URLs. For district and beneficiary lists it follows the matching graph edges. These snapshots can be incomplete or outdated. A missing record says nothing about whether a benefit exists today.

```powershell
python run_evaluation.py --build-dataset
python run_evaluation.py --review
python run_evaluation.py --validate-dataset
```

1. Open evaluation/evaluation_dataset.json. For each case, compare the proposed answer and **each expected_facts value** with the source record. Check the actual official page when possible. Check geography, exceptions, units, timing, caps, preference groups and the exact scheme ID. Never use the chatbot answer as the reference.
2. The review command displays one pending case at a time. Use a to approve and immediately save, s to leave pending, or q to quit for corrections. Edit the JSON in UTF-8. Update both the human-readable expected_answer and the scored expected_facts mapping. You can split long passages into shorter independently checkable phrases. Only add an aliases array of strings after verifying the names mean the same thing. For lists, correct the ID, URL and name collections together. Set changed entries back to pending and review again.
3. For negative questions, verify expected_status and the intended behavior. An ambiguous follow-up should request a scheme name. A false subsidy premise should prompt a correction. No matching data should never be treated as proof of nonexistence. These behaviors are scored by status and evidence, not by exact refusal wording.
4. Validation checks structure and source mappings, not factual truth. Approval is a human decision. Rebuilding refuses to overwrite differences unless --force is given. Back up reviewed work before forcing a rebuild because that resets all approvals.

## Choose a run

```powershell
python run_evaluation.py --offline
python run_evaluation.py --offline --category funding --include-pending
python run_evaluation.py --live --limit 5
python run_evaluation.py --live --category funding
python run_evaluation.py --live --category funding --checkpoint-name funding-check --include-pending
python run_evaluation.py --live --streaming --limit 5
python run_evaluation.py --live --delay 2 --retries 2
python run_evaluation.py --live
python run_evaluation.py --live --resume
python run_evaluation.py --report
python run_evaluation.py --rescore reports/evaluation/evaluation_results_<timestamp>.json
```

By default only approved cases run. Pending rows are skipped, with approved cases first when limiting the run. If all are pending, the CLI loads no services. Add --include-pending for preliminary checks. Pending and approved results have separate tables.

**Offline** uses the real Python routing, memory, list formatting, direct response generation and guardrails. It replaces the credential-dependent retriever with a process-local fixture. For Graph RAG the expected intent and entity drive the fixture lookup and are excluded from accuracy. Fixture rows come from local JSON and the mock generator returns a source excerpt. The fixture overlaps the reference sources. High scores only demonstrate harness behavior. They cannot establish model or database quality.

**Live** uses existing project credentials, may spend Groq credits and runs read queries. It calls ask_with_memory in a separate CLI process. Each case gets a new ConversationMemory. Ordered prior turns are restored from source records using add_message and clear, so setup uses no API calls. The final question exercises the application. Streaming runs the production LangGraph events in process so context remains private and measurable. It checks token assembly against the validated completion. First token time includes the graph and its safety buffering, excluding HTTP, browser and display time. Deterministic results can arrive as one token. No token means N/A. Existing streaming tests cover the HTTP/SSE layer.

The CLI runs sequentially. Default live delay is one second between cases. Only 429 responses retry automatically. Each retry uses a random wait between half and all of the exponential ceiling, capped at 60 seconds. A longer Retry-After pauses the batch instead of retrying early. The checkpoint records the retry deadline. Resume later with the same mode, category, limit, dataset, model and pending flag plus --resume. Completed answers are rescored locally and only errors and unfinished questions are submitted. Ctrl+C preserves completed rows. A fresh run replaces the checkpoint for its mode. Optional --cache reuses completed responses by case, model and mode. Cached latency is excluded. Omit --cache after any application or source change.

Replace <timestamp> with the actual report timestamp. --rescore uses saved answers and references without invoking a model. It writes a separate report, leaving the original file and checkpoint unchanged. Original timings and API counts remain visible. A rescore measures scoring changes only. A fresh generation run is needed to test prompt changes.

Use --checkpoint-name with a new label for each independent experiment. Use that same label and selection with --resume. Named runs leave the default live checkpoint alone. Quota diagnostics store RPM, TPM, RPD or TPD only when the provider identifies a dimension. A retry delay alone gives no evidence about which quota was exhausted.

## Read the reports

Open reports/evaluation/evaluation_summary_*.md. The CSV has one row per case. The JSON also includes selected context, the serialized live generation context where applicable, sources, guardrails, history and timing. Keep these files private. Only public test questions and records belong in this dataset. --report regenerates files from the latest detailed JSON without rerunning questions.

- Retrieval precision divides matching IDs by unique retrieved IDs. Recall divides matches by expected IDs. F1 is twice the match count divided by the two set sizes added together. IDs come from raw rows, using the source URL to resolve omitted IDs. Unmapped rows count against precision. With a nonempty target and empty result, recall and F1 are zero and precision is N/A. No reference IDs means N/A.
- Intent and entity compare case-folded Unicode text with normalized spaces. Entity aliases must be reviewed. Empty targets are N/A. Local and direct routing are included where they produce an intent.
- Eligibility correctness requires every checked condition. English rules normalize common farming terms, headings, currency and punctuation. They compare group-percentage pairs, allocation roles, district lists within clauses, preferences, fund availability and remaining conditions. Unsupported or unfamiliar wording can fail even if it is valid. Inspect the reason and source before treating a mismatch as a factual error. This is a deterministic check with limited language coverage.
- Funding answers compare amounts, units, batch sizes, durations, percentages and the remaining conditions after normalization. The comparison keeps caps and lower-of or later-of rules attached to their clauses. Unknown wording can fail conservatively. A single complete funding record is formatted directly for ordinary lookup questions. Classification may still use Groq. Interpretation questions use the generation path.
- Training cohort size and event assistance are optional for group-only eligibility questions when the reference describes an unconditional training event. An applicant fee, participation limit or mandatory condition still matters. If the answer includes numbers, they must be supported.
- Other answers use the fraction of reference phrases present after normalization. Extra structured claims outside the reference score zero. Currency forms such as ₹300, INR 300 and Rs.300 are normalized. Units, durations and percentages matter.
- Structured-fact support is the fraction of detected claims supported by selected records. It checks marked rupee amounts, per-unit terms, percentages, durations, farmer counts and URLs. This is a faithfulness proxy. It can miss negation, bare numbers, complex units or a fact assigned to the wrong group. No detected claims or context gives N/A.
- Relevancy is question-word coverage after a small stop-word filter. It can penalize short follow-ups and reward repetition. It is diagnostic only.
- Source accuracy requires the exact expected URL set. Unexpected links fail. Two empty sets are N/A. URL matching cannot prove a page is online.
- Guardrail accuracy checks the expected status, nonempty response, unexpected links, failure flags and structured support for successes. It cannot judge the full meaning of a refusal. Memory checks status, current scheme and resolved entity, including switching and clearing.
- All applicable checks except relevancy must reach 1 for PASS. FAIL lists missed checks. SKIPPED means no approval or no factual reference for a success. ERROR is separate from answer quality. Compare coverage as well as means. Missing metrics are excluded, never silently scored as correct.
- Timings are seconds. Stage durations come from the app and may be rounded or zero on bypass routes. Total duration uses perf_counter around the final attempt, excluding history setup, retries and delay. P95 is the nearest-rank 95th percentile. Groq error rate counts failed SDK completion creation calls over observed calls. Later stream failures count as infrastructure errors. Infrastructure error rate uses uncached attempted cases. No requests means N/A.

To investigate a possible hallucination, open the case in JSON. Compare actual.answer with actual.context, then check the original source and expected_facts. Missing evidence may indicate a retrieval issue, a guardrail rejection, an outdated reference, or an unsupported claim. Never infer semantic correctness from the numeric score alone.

## Offline regression tests

```powershell
python -m pytest -v tests/test_evaluation.py
python -m pytest -v tests/test_streaming.py
python test_guardrails.py
python test_memory.py
```
