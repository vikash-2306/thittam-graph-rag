"""Deterministic eligibility checks and restart safety. No live clients."""
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from evaluation.dataset_builder import DATASET, read
from evaluation.evaluator import assess, retry_delay, run
from evaluation.metrics import correctness, score


def check(reference, answer):
    return correctness(answer, {"description": reference}, intent="eligibility")


PULSE = ("All farmers who raise seed farms with Pulses crop are eligible to avail "
         "the subsidy subject to availability of funds. SC/ST 24%, Farm Women 20%")
MAIZE = ("All maize growing farmers in the Districts of Erode, Salem and Madurai. "
         "Preference will be given to Small/Marginal farmers "
         "24% flow to SC/ST farmers will be ensured 20% flow to women farmers/ women groups")
FEE = ("Farmers who have offered the soil sample for testing by paying prescribed fee "
       "of Rs.5/- each for Macro and Micro nutrient testing")


@pytest.mark.parametrize("reference,answer", [
    (MAIZE, "**Eligibility**\nFarmers who cultivate maize in Madurai, Salem and Erode.\n"
     "**Preferred groups**: small and marginal farmers\n"
     "- 20 % reserved for women farmers or women groups\n"
     "- 24 % of the subsidy flow is earmarked for SC/ST farmers"),
    (PULSE, "- Farmers raising pulse seed farms.\n- Condition: Fund availability.\n"
     "Women farmers: 20 percent; Scheduled Castes (SC) / Scheduled Tribes (ST): 24 %."),
    (FEE, "Farmers who submitted a soil sample for testing and paid the fee of "
     "**₹5** each for macro and micro nutrient testing."),
    ("Those farmers who produce and supply foundation and certified seeds to the Department "
     "are elligible to avail of the benefit", "Farmers producing and supplying "
     "foundation and certified seeds to the Department."),
    ("Farmers are eligible limited to target", "Eligible farmers, limited to target."),
])
def test_equivalent_conditions(reference, answer):
    assert check(reference, answer) == 1


@pytest.mark.parametrize("reference,answer", [
    (PULSE, PULSE.replace("subject to availability of funds", "")),
    (PULSE, PULSE.replace("subject to", "regardless of")),
    (PULSE, PULSE.replace("24%", "25%")),
    (PULSE, PULSE.replace("24%", "20%").replace("Women 20%", "Women 24%")),
    (PULSE, PULSE.replace("Farm Women", "Small farmers")),
    (PULSE, PULSE.replace("24%", "24% subsidy")),
    (PULSE, PULSE.replace("20%", "20% individual subsidy")),
    (PULSE, PULSE.replace("24%", "").replace("20%", "")),
    (PULSE, PULSE + " Eligibility is limited to SC/ST applicants."),
    (PULSE, PULSE + " Funds are not required."),
    (PULSE, PULSE + " Each farmer receives INR 5000."),
    (PULSE, PULSE.replace("seed farms", "farms")),
    (MAIZE, MAIZE.replace("Salem and ", "")),
    (MAIZE, MAIZE.replace("Erode", "Theni")),
    (MAIZE, MAIZE.replace("Erode", "Erode, Mumbai")),
    (MAIZE, MAIZE.replace("in the Districts", "outside the Districts")),
    ("Farmers in Salem excluding Erode", "Farmers in Erode excluding Salem"),
    (MAIZE, MAIZE.replace("flow to", "subsidy for")),
    (MAIZE, MAIZE.replace("Preference will be given to", "Only")),
    (MAIZE, MAIZE.replace("/ women groups", "")),
    (MAIZE, MAIZE.replace("maize", "paddy")),
    (MAIZE, MAIZE + " All other districts are eligible too."),
    (FEE, FEE.replace("Rs.5", "Rs.50")),
    (FEE, FEE.replace("each", "per hectare")),
    (FEE, FEE.replace("paying", "waiving")),
    (FEE, FEE.replace("Macro and Micro", "Macro or Micro")),
    ("Tenant farmers are excluded.", "Tenant farmers are eligible."),
    ("Farmers must produce and supply seed", "Farmers must produce or supply seed"),
    ("Farmers are eligible limited to target", "All farmers are eligible"),
])
def test_factual_change_fails(reference, answer):
    assert check(reference, answer) == 0


def test_rescore_preserves_evidence():
    case = dict(question="Who qualifies?", expected_status="success",
                expected_facts={"description": PULSE}, expected_entity="Example",
                expected_intent="eligibility")
    actual = dict(answer=PULSE, context=[PULSE], intent="eligibility",
                  entity="Example", status="success", total_time=2)
    row = dict(case, actual=actual, attempts=1, metrics={"answer_correctness": 0}, outcome="FAIL")
    updated = assess(row)
    assert updated["metrics"]["answer_correctness"] == 1
    assert updated["actual"] == actual and updated["outcome"] == "PASS"
    assert row["outcome"] == "FAIL"
    error = dict(row, outcome="ERROR", actual={}, metrics={})
    assert assess(error) == error
    assert score(dict(case, expected_facts={}), actual)["answer_correctness"] is None


def limited(hint):
    err = RuntimeError()
    err.response = SimpleNamespace(status_code=429, headers={"Retry-After": hint})
    return err


def test_jitter_and_header(monkeypatch):
    jitter = Mock(side_effect=lambda low, high: (low + high) / 2)
    monkeypatch.setattr("evaluation.evaluator.random.uniform", jitter)
    assert retry_delay(limited(""), 2) == 3
    jitter.assert_called_once_with(2, 4)
    assert retry_delay(limited("8.5"), 1) == 8.5
    assert retry_delay(limited("bad"), 20) == 45
    assert retry_delay(limited("150"), 1) == 150
    date = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=90), usegmt=True)
    assert 87 < retry_delay(limited(date), 0) <= 90


def test_streaming_hints():
    from stream_graph import retry_seconds
    assert retry_seconds("2.25") == 3
    assert retry_seconds("12") == 12
    assert retry_seconds("unknown") is None
    date = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=90), usegmt=True)
    assert 87 < retry_seconds(date) <= 90


def test_resume_retries_only_errors(tmp_path):
    cases = read(DATASET)[:4]
    def success(c):
        return dict(answer=c["expected_answer"], status="success", context=[c["expected_facts"]],
                    retrieved_scheme_ids=c["expected_scheme_ids"], sources=c["expected_sources"],
                    intent=c["expected_intent"], entity=c["expected_entity"])
    responses = [success(cases[0]), RuntimeError(), dict(success(cases[2]), answer="Incomplete"),
                 success(cases[3])]
    args = (tmp_path, "live", "mock")
    initial = run(cases, Mock(side_effect=responses), *args, include_pending=True)
    assert [r["outcome"] for r in initial] == ["PASS", "ERROR", "FAIL", "PASS"]
    interrupted = Mock(side_effect=KeyboardInterrupt())
    assert run(cases, interrupted, *args, include_pending=True, resume=True) == initial
    retry = Mock(side_effect=success)
    resumed = run(cases, retry, *args, include_pending=True, resume=True)
    retry.assert_called_once_with(cases[1])
    assert [r["id"] for r in resumed] == [c["id"] for c in cases]
    assert resumed[1]["outcome"] == "PASS" and resumed[1]["attempts"] == 2
    assert resumed[2:] == initial[2:]


def test_resume_obeys_unexpired_retry_after(tmp_path):
    cases = read(DATASET)[:2]
    invoke = Mock(side_effect=limited("600"))
    args = (cases, invoke, tmp_path, "live", "mock")
    rows = run(*args, include_pending=True)
    assert run(*args, include_pending=True, resume=True) == rows
    invoke.assert_called_once()


def test_cancel_during_backoff_preserves_deadline():
    from evaluation.evaluator import evaluate
    invoke = Mock(side_effect=limited("30"))
    row = evaluate(read(DATASET)[0], invoke, sleep=Mock(side_effect=KeyboardInterrupt()))
    assert row["outcome"] == "ERROR" and row["reason"] == "rate_limit"
    assert row["retry_at"] > datetime.now(timezone.utc).timestamp()
    invoke.assert_called_once()


def test_gemini_headings_and_unstated_percentage_role():
    from evaluation.dataset_builder import DATASET, read
    from evaluation.metrics import eligibility_issues
    seed, pulse = read(DATASET)[9:11]

    def issues(case, answer):
        return eligibility_issues(answer, case["expected_facts"], case["expected_entity"])

    answer = (f'The eligibility criteria for the "{seed["expected_entity"]}" scheme are as follows:\n'
              '*   **Eligible Group:** Farmers who produce and supply Foundation and Certified Class '
              'seeds to the Department are eligible to avail of the benefits.')
    assert not issues(seed, answer)
    assert issues(seed, answer.replace("and supply", "or supply"))
    assert issues(seed, answer.replace("are eligible", "are not eligible"))
    assert issues(seed, answer.replace(seed["expected_entity"], "Another scheme"))
    source = pulse["expected_answer"]
    assert not issues(pulse, source)
    assert "unsupported subsidy rate" in issues(pulse, source.replace("24%", "24% individual subsidy"))
    assert not issues(pulse, source + "\n**Preferred groups:** SC/ST, Farm Women")
    assert issues(pulse, source + "\n**Preferred groups:** SC/ST, Other")
    for change in ("24% allocation", "20%"):
        assert "percentage/group or allocation role" in issues(pulse, source.replace("24%", change))
    assert issues(pulse, source.replace("subject to availability of funds", ""))
