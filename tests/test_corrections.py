"""Transitions below use private copies only. No production CLI mutation commands."""
import json
from shutil import copyfile

import pytest

from apply_corrections import export
from data_verification import DATA, Ledger, digest, read, validate, rank_sources
from datetime import date

KEY = "UYEGP-v1"
SID = "MzM="


@pytest.fixture
def ledger(tmp_path):
    for file in ("verified_overrides.json", "policy_sources.json", "clean_schemes.json"):
        copyfile(DATA / file, tmp_path / file)
    (tmp_path / "correction_history.json").write_text('{"events":[],"active":{}}')
    return Ledger(tmp_path)


def decision(l):
    c = l.proposals[KEY]
    return dict(fingerprint=l.fingerprint(c), applicability_confirmed=True,
                confirmed_fields=list(c["corrected_values"]),
                resolutions={k: dict(source=rank_sources(c, l.sources, k, date.today())[0],
                                     reason="Synthetic review for temp dataset")
                             for k in c["conflicts"]})


def test_isolation(ledger):
    assert ledger.effective(SID)["funding_pattern"] == "15% of Project Cost"
    with pytest.raises(ValueError):
        ledger.change(KEY, "APPLIED", "test")
    assert not ledger.state["events"]


def test_approved_overlay_rollback_and_idempotence(ledger):
    original = ledger.effective(SID)
    before = (ledger.folder / "clean_schemes.json").read_bytes()
    ledger.change(KEY, "APPROVED", "test", decision(ledger))
    assert ledger.effective(SID) == original
    assert ledger.change(KEY, "APPLIED", "test")
    assert Ledger(ledger.folder).effective(SID)["subsidy_percent"] == 25
    assert not ledger.change(KEY, "APPLIED", "test")
    ledger.change(KEY, "ROLLED_BACK", "test")
    assert ledger.effective(SID) == original
    assert len(ledger.state["events"]) == 3
    assert len(list((ledger.folder / "correction_backups").glob("*.json"))) == 3
    assert before == (ledger.folder / "clean_schemes.json").read_bytes()


def test_rejection(ledger):
    ledger.change(KEY, "REJECTED", "test")
    with pytest.raises(ValueError):
        ledger.change(KEY, "APPLIED", "test")


def test_duplicate(ledger):
    p = ledger.folder / "verified_overrides.json"
    p.write_text(json.dumps(read(p) * 2))
    with pytest.raises(ValueError, match="Duplicate"):
        Ledger(ledger.folder)


@pytest.mark.parametrize("field,value", [("subsidy_percent", -1), ("subsidy_percent", 101),
    ("maximum_subsidy_inr", 999999), ("age_general", [46, 18]), ("age_special", [18, 200])])
def test_invalid_claim(ledger, field, value):
    c = ledger.proposals[KEY]
    c["corrected_values"][field] = c["field_level_evidence"][field]["claim"] = value
    c["corrected_record_hash"] = digest({**ledger.rows[SID], **c["corrected_values"]})
    with pytest.raises(ValueError):
        validate(c, ledger.rows[SID], ledger.sources)


def test_missing_evidence(ledger):
    c = ledger.proposals[KEY]
    del c["field_level_evidence"]["department"]
    with pytest.raises(ValueError, match="evidence"):
        validate(c, ledger.rows[SID], ledger.sources)


def test_unresolved_conflict(ledger):
    d = decision(ledger)
    d["resolutions"]["funding_pattern"]["source"] = "directory"
    with pytest.raises(ValueError, match="Resolve conflict"):
        ledger.change(KEY, "APPROVED", "test", d)


def test_hash_mismatch(ledger):
    ledger.rows[SID]["department"] = "changed"
    with pytest.raises(ValueError, match="Original record hash"):
        validate(ledger.proposals[KEY], ledger.rows[SID], ledger.sources)


def test_stale_approval(ledger):
    ledger.change(KEY, "APPROVED", "test", decision(ledger))
    path = ledger.folder / "policy_sources.json"
    src = read(path)
    src["policy"]["reference"] += " revised"
    path.write_text(json.dumps(src))
    with pytest.raises(ValueError, match="Evidence changed"):
        Ledger(ledger.folder).change(KEY, "APPLIED", "test")


def test_impact_is_read_only(ledger, tmp_path, monkeypatch):
    import socket
    monkeypatch.setattr(socket.socket, "connect", lambda *a: pytest.fail("network"))
    files = [DATA / f for f in ("raw_schemes.json", "clean_schemes.json", "knowledge_graph.json",
                                 "extraction_checkpoint.json", "correction_history.json")]
    files.append(DATA.parent / "evaluation/evaluation_dataset.json")
    before = [p.read_bytes() for p in files]
    dest = tmp_path / "preview"
    assert not export(ledger, dest)
    dry = read(dest / "dry_run.json")[KEY]
    assert not dry["would_apply"] and dry["blockers"] == ["PENDING_APPROVAL"]
    assert dry["effective_hash"] == dry["simulated_hash"] != dry["proposed_hash"]
    assert before == [p.read_bytes() for p in files]
    cases = read(dest / "evaluation_proposals.json")[KEY]
    assert {x["id"] for x in cases} == {"EVAL_004", "EVAL_026", "EVAL_036"}
    assert "Scheme:MzM=" not in cases[-1]["proposed_scheme_ids"]
    assert all(x["review_required"] for x in cases)
    graph = read(dest / "neo4j_proposals.json")[KEY]
    assert {x["proposed"]["relationship"] for x in graph["relationships"]} == {
        "OFFERS", "BENEFITS", "HAS_FUNDING", "HAS_ELIGIBILITY"}


def test_future_source_excluded(ledger):
    ledger.sources["policy"]["effective_date"] = "2099-01-01"
    assert not rank_sources(ledger.proposals[KEY], ledger.sources, "funding_pattern", date.today())
