# Reviewed corrections

## Field-level revisions

UYEGP-v2 is a separate pending proposal. Preserve UYEGP-v1 for history.
Use review_UYEGP-v2.json from the current report bundle. Never transfer
an earlier review or its fingerprint. With FIELD_LEVEL proposals select only
the independently verified atomic keys in confirmed_fields and document
each selected conflict. Applicability confirmation covers only that selection.
The approval event binds this selection to the proposal and source fingerprint.
The ledger status describes the workflow step. Only the selected fields are
authorized, even when the event is called APPROVED. A further selection or
resolution requires a separately reviewed revision, not edits to a signed review.

Conditions in excluded_conditions cannot be selected. Treat a null income
result as undetermined. Never infer eligibility from minimum education alone.
When eligibility_decision_allowed is false, withhold individual eligibility
decisions. The proposed numeric graph properties and funding label are review
material only. A pending composite description, funding pattern or eligibility
answer is intentionally absent. After explicit application the overlay computes
text exclusively from the selected values. The authoritative source is separate
from the historical directory. Consult field_level_evidence for each citation.
For scoped revisions compute corrected_record_hash using digest(candidate(c,
original, sources)) from correction_fields. This hashes the review preview,
not an assumed future selection. The simulated hash covers the actual subset.

## Legacy full-record revisions

Keep proposals and evidence under version control. Treat existing revisions as immutable.
Each version is a complete overlay against one original cleaned record, never a patch
against another override. Add a new ID and higher version for a revision. Use the
canonical JSON digest from data_audit.facts.digest on the entire original dictionary
and on the dictionary merged with corrected_values. Record missing original keys as
null in original_values. Maintain one source registry entry per document version.

Run python apply_corrections.py with --list, --validate, --preview, --check-impact
or --dry-run. Each reporting mode emits the same complete bundle. Structural
validation does not attest policy currency. The reviewer must establish jurisdiction,
applicability, effective period, claimant group, limits and units. An undated source
does not prove currency. Prefer applicable orders over policy notes and dedicated
portals. Directory and scraped records alone cannot support a correction.

Copy the numbered review template from the matching preview to a separate file.
Verify its fingerprint against the preview. Document each conflict in resolutions
using a source ID from the applicable field evidence and a specific reason with
page or section. Include every independently checked field name in confirmed_fields
and set applicability_confirmed to true only after completing the review.
If the proposed meaning changes, prepare a new revision and rerun the checks.
For UYEGP resolve trading-only scope, the conflicting income and age rules,
the beneficiary mapping and current applicability before signing off.

Future operations, in separate steps, with a real operator name in place of NAME:

    python apply_corrections.py --approve ID --actor "NAME" --review review.json
    python apply_corrections.py --dry-run
    python apply_corrections.py --apply ID --actor "NAME"
    python apply_corrections.py --rollback ID --actor "NAME"

Use --reject ID --actor "NAME" instead of approving an unsuitable proposal.
Rejected or rolled-back revisions require a new revision. Roll back an active
version before activating a replacement. The authoritative lifecycle state is
the event history in data/correction_history.json. Approval leaves the proposal
snapshot unchanged. Backups in data/correction_backups precede each transition.
Keep write permissions restricted. The actor is self-declared, not authenticated.
A stale .correction.lock after interruption requires operator investigation.

Read a reviewed record explicitly with Ledger().effective(scheme_id) from
data_verification. Reload the ledger after changes. Existing consumers use
their unchanged snapshots. No automatic publication to the chatbot, database,
audit references or evaluation framework occurs. Never import the graph proposal
as a graph snapshot. Review shared edges, source citations, caches, graph
fingerprints and independent evaluation changes as a separate release.
