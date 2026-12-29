# THITTAM independent audit

Run from the repository with the existing virtual environment. Only reports/data_audit is written.
The audit reads raw_schemes.json, clean_schemes.json, extraction_checkpoint.json,
knowledge_graph.json and evaluation/evaluation_dataset.json. The graph and evaluation
can repeat a source error. Agreement across copies does not verify policy currency.

```powershell
python run_data_audit.py --offline
python run_data_audit.py --neo4j
python run_data_audit.py --online --limit 5 --delay 3
python run_data_audit.py --online
python run_data_audit.py --full
python run_data_audit.py --resume
python run_data_audit.py --report
```

Neo4j uses two MATCH queries inside execute_read. Prefer a read-only account.
Full mode includes Neo4j and portal checks. Report mode re-exports the latest JSON.
Online mode checks robots.txt, waits at least three seconds by default, allows
three attempts, uses 5 s connect and 15 s read timeouts and never follows redirects.
A blocked host or exhausted retry budget pauses the run. Respect the site's
Retry-After before resuming. Resume retains the original scope and checks input
fingerprints. A successful named page is cached for 24 hours. Hash changes
compare rendered text with the previous successful cached fetch. Dates are
extracted only from explicit labels. PDF content and JavaScript are not executed.

## Review rules

ID, title, department, beneficiary, description and official URL are required.
Funding and application gaps warrant review. Missing structured eligibility
is checked against narrative markers. Optional blanks appear separately.
An Agriculture mapping paired with manufacturing or industrial terms is a
review signal. Similar names use a 0.88 ratio or a common long title before
a hyphen. These candidates may be legitimate scheme variants.

Full field comparisons preserve number order and surrounding roles. Currency
and percent spelling variants are normalized. Wording changes may need human
review. Different rates, caps, deadlines and beneficiary restrictions are
never silently merged. The heuristic does not reason over arbitrary prose.

leads.json holds unverified review leads. A reviewer may supply a separate
data_audit/manual_evidence.json object keyed by exact scheme ID after reviewing
the original government order and resolving all issues. Each entry requires
order_url (independent HTTPS government document), page_reference,
effective_from and valid_through (ISO dates), verified_at (timestamp with
timezone), all_facts_confirmed (true), record_hash and source_content_hash
from the matching online audit. The reviewer is responsible for authenticity
and applicability. A dated attestation plus an unchanged matching page and
record with no open flags can qualify as VERIFIED. This file is never created
automatically. A portal match alone is SOURCE_MATCH_ONLY at best.
