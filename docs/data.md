# Data provenance and reuse

The source for this snapshot is the [Government of Tamil Nadu scheme directory](https://www.tn.gov.in/scheme_list.php?dep_id=Mg==). Individual entries retain the source URL and scraped record ID. The collection date describes retrieval, not the policy's effective period.

| File | Use |
|---|---|
| [Raw records](../data/raw_schemes.json) | Original page text for comparison. HTML file paths describe local capture artifacts, which are excluded. |
| [Clean records](../data/clean_schemes.json) | Directory lookup and canonical scheme matching |
| [Extraction snapshot](../data/extraction_checkpoint.json) | Extracted and validated entities used by the offline data audit and regression tests |
| [Graph](../data/knowledge_graph.json) | Importable graph of 53 schemes, 157 total nodes and 440 relationships |
| [Evaluation cases](../evaluation/evaluation_dataset.json) | Reference facts and review state |
| [Policy sources](../data/policy_sources.json) | Source references for pending corrections |

The extraction snapshot is a required audit input. It is distinct from resumable evaluation checkpoints. No credentials are needed to read these files. Portal HTML, screenshots of third-party pages, API caches, scrape logs and full runtime reports are excluded.

## Coverage and accuracy

The starting directory is department-filtered. All 53 clean records carry the same department label, including some industrial schemes. The offline audit flagged 19 mappings for review. Two records lack both funding and application fields. Eligibility often appears in narrative text. The UYEGP funding conflict is unresolved in the production snapshot. Neither pending revision has been applied.

Use `python run_data_audit.py --offline` to compare local copies and `python apply_corrections.py --dry-run` to inspect pending changes. No online verification or correction approval is needed for the demo.

## Rights

Government material is attributed to its original publisher. No open redistribution license for the original directory text was confirmed during preparation. Check the [portal policy](https://www.tn.gov.in/privacy.php) and obtain any necessary permission before public redistribution. This repository does not grant rights over government materials or endorse their reuse. The [Cytoscape.js license](../ui_assets/LICENSE) applies separately to the bundled visualization library.
