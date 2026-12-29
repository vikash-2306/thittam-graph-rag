"""Field approval tests operate exclusively on disposable ledger copies."""
import json
from shutil import copyfile

import pytest

from apply_corrections import export
from correction_fields import MONEY, income_condition
from data_verification import DATA, Ledger, read, validate

KEY = "UYEGP-v2"
SID = "MzM="


@pytest.fixture
def ledger(tmp_path):
    for name in ("verified_overrides.json", "policy_sources.json", "clean_schemes.json"):
        copyfile(DATA / name, tmp_path / name)
    (tmp_path / "correction_history.json").write_text('{"events": [], "active": {}}')
    return Ledger(tmp_path)


def review(l, keys=MONEY):
    return dict(fingerprint=l.fingerprint(l.proposals[KEY]), confirmed_fields=list(keys),
                applicability_confirmed=True, resolutions={
                    "subsidy_percent": dict(source="policy", reason="Temporary test fixture")})


def test_version_isolation(ledger):
    old = ledger.fingerprint(ledger.proposals["UYEGP-v1"])
    assert old == "8bd4900417f4b45488c222e36f61813b43c4792d3bd489440f78ab918ba0da3e"
    assert ledger.fingerprint(ledger.proposals[KEY]) != old
    with pytest.raises(ValueError, match="exact proposed version"):
        ledger.change(KEY, "APPROVED", "test", dict(review(ledger), fingerprint=old))
    assert ledger.state["events"] == []


@pytest.mark.parametrize("amount", [799999, 800000, 800001, 150000])
def test_undecided_income(ledger, amount):
    c = ledger.proposals[KEY]
    assert income_condition(c, amount) is None
    op = c["conditions"]["income_operator"]
    assert {op["proposed_value"], *op["competing_values"]} == {"<", "<="}


def test_income_comparison_semantics(ledger):
    c = ledger.proposals[KEY]
    for name in ("income_operator", "annual_family_income_inr"):
        c["conditions"][name]["resolution_status"] = "APPROVED"
    assert income_condition(c, 800000) is False
    c["conditions"]["income_operator"]["proposed_value"] = "<="
    assert income_condition(c, 800000) is True


def test_review_conflict(ledger):
    proposal = ledger.proposals[KEY]
    for key in proposal["conditions"]:
        with pytest.raises(ValueError, match="field approval"):
            ledger.change(KEY, "APPROVED", "test", review(ledger, [key]))
    proposal["conditions"]["eligible_activities"]["resolution_status"] = "APPROVED"
    with pytest.raises(ValueError, match="Incomplete conflict"):
        validate(proposal, ledger.rows[SID], ledger.sources)


def test_partial_approval_isolated(ledger, tmp_path):
    baseline = ledger.effective(SID)
    ledger.change(KEY, "APPROVED", "test", review(ledger))
    assert ledger.effective(SID) == baseline
    export(ledger, tmp_path / "report")
    sim = read(tmp_path / "report/dry_run.json")[KEY]
    assert sim["would_apply"] and sim["simulated_hash"] != sim["proposed_hash"]
    ledger.change(KEY, "APPLIED", "test")
    current = ledger.effective(SID)
    assert not ledger.change(KEY, "APPLIED", "test")
    assert current["source_url"] == ledger.sources["policy"]["url"]
    assert current["original_source_url"] == baseline["source_url"]
    assert set(current["field_level_evidence"]) == set(MONEY)
    assert not current["eligibility_decision_allowed"]
    assert not current["eligibility"] and not current["income"]
    assert "25%" in current["funding_pattern"] and "375000" in current["funding_pattern"]
    assert all(x not in current["description"] for x in ("800000", "8th", "trading", "18 to"))
    assert "beneficiaries" not in current and "application_process" not in current
    ledger.change(KEY, "ROLLED_BACK", "test")
    assert ledger.effective(SID) == baseline


def test_one_term_does_not_copy_others(ledger):
    ledger.change(KEY, "APPROVED", "test", review(ledger, ["maximum_project_cost_inr"]))
    ledger.change(KEY, "APPLIED", "test")
    row = ledger.effective(SID)
    assert "1500000" in row["funding_pattern"] and "%" not in row["funding_pattern"]
    assert "375000" not in row["description"] and "subsidy_percent" not in row


def test_preview_sources_and_counts(ledger, tmp_path):
    folder = tmp_path / "reports"
    assert not export(ledger, folder)
    s = ledger.sources
    directory = s["directory"]["url"]
    preview = read(folder / "preview.json")[1]["corrected_record"]
    assert preview["original_source_url"] == directory
    assert preview["source_url"] == s["policy"]["url"]
    assert preview["funding_pattern"] is None and preview["description"] is None
    graph = read(folder / "neo4j_proposals.json")[KEY]
    assert [graph["properties"][k] for k in MONEY] == [25, 375000, 1500000, 10, 5]
    assert all(type(graph["properties"][k]) is int for k in MONEY)
    assert all(r["proposed"]["relationship"] != "HAS_ELIGIBILITY" for r in graph["relationships"])
    cases = {c["id"]: c for c in read(folder / "evaluation_proposals.json")[KEY]}
    assert s["policy"]["url"] in cases["EVAL_004"]["proposed_sources"]
    assert s["application"]["url"] in cases["EVAL_026"]["proposed_sources"]
    assert all(directory not in case["proposed_sources"] for case in cases.values())
    case = cases["EVAL_036"]
    assert len(set(case["proposed_scheme_ids"])) == len(case["proposed_scheme_ids"]) == 17
    assert "Scheme:MzM=" not in case["proposed_scheme_ids"]
    assert len(case["proposed_sources"]) == 17
    assert not read(folder / "review_UYEGP-v2.json")["confirmed_fields"]
