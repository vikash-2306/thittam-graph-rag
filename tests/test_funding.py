"""Funding, entity and eligibility regression cases with no external calls."""
import importlib
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from evaluation.adapter import Pipeline, application
from evaluation.dataset_builder import DATASET, read
from evaluation.evaluator import evaluate, run
from evaluation.metrics import correctness, entity_match, score
from rate_limits import quota_kind


def case(number):
    return next(c for c in read(DATASET) if c["id"] == f"EVAL_{number:03}")


def check(number, answer):
    row = case(number)
    return correctness(answer, row["expected_facts"], intent=row["expected_intent"],
                       entity=row["expected_entity"])


@pytest.mark.parametrize("number,answer", [
    (17, "₹300 per farmer for a 2-day session."),
    (17, "The subsidy for the **Training to Farmers** scheme is Rs. 300 per farmer for a 2‑day training session."),
    (18, "INR 1,000 per quintal"),
    (19, "The scheme provides a subsidy of ₹15,000 per batch of 50 farmers for training on pulses production technologies."),
    (19, "INR 15000 for a batch of 50 farmers"),
    (20, "100 percent of the cost."),
    (21, "20 percent discount on power consumption charges for 36 months starting from the later of: "
         "- the date of commencement of production, or - the date of power connection."),
    (21, "20% on power consumption charges for 36 months from the power connection date or production start date, whichever is later."),
    (22, "₹112500 per batch of 50 farmers for a 3-day visit"),
    (22, "INR 1,12,500 per batch of 50 farmers for 3 days."),
    (23, "50% of the cost of material plus transport capped at ₹750 per hectare whichever is less."),
    (23, "The lesser of 50% of the cost of material plus transport and INR 750 per hectare."),
])
def test_equivalent_funding(number, answer):
    assert check(number, answer) == 1


@pytest.mark.parametrize("number,answer", [
    (17, "₹300 per batch for 2 days"),
    (17, "₹300 per farmer for 3 days"),
    (17, "₹300 per farmer for 2 days. Additional ₹100 per farmer."),
    (17, "No subsidy of ₹300 per farmer for 2 days."),
    (18, "₹1000 per hectare"),
    (19, "INR 15001 per batch of 50 farmers"),
    (19, "₹15,000 per batch of 51 farmers"),
    (19, "₹15,000 per farmer for a batch of 50 farmers"),
    (20, "99 percent of the cost"),
    (21, "20% on power consumption charges for 36 months from the earlier of production start date or power connection date."),
    (21, "20% on power consumption charges for 36 months from the production start date."),
    (21, "20% on power consumption charges for 36 months from date of commencement of production or date of power connection."),
    (22, "₹112500 per batch of 50 farmers"),
    (22, "₹112500 per batch of 50 farmers for a 2-day visit"),
    (23, "50% of the cost of material plus transport whichever is less"),
    (23, "50% of the cost of material plus transport limited to ₹750 per hectare"),
    (23, "50% of the cost of material plus transport limited to ₹750 per hectare whichever is higher"),
    (23, "50% of the cost of material limited to ₹750 per hectare whichever is less"),
])
def test_financial_mismatches(number, answer):
    assert check(number, answer) == 0


def test_conditions_are_attached_to_payments():
    facts = {"funding_pattern": "₹500 per farmer subject to availability of funds"}
    assert correctness("Rs.500 per farmer", facts) == 0
    facts = {"funding_pattern": "₹500 per farmer and ₹600 per batch"}
    assert correctness("₹600 per farmer and ₹500 per batch", facts) == 0


@pytest.mark.parametrize("number,short", [
    (20, "Distribution of Minikits"),
    (22, "Visit of Contract Farming farmers to the Research Stations"),
])
def test_entity_is_not_inferred_from_retrieval(number, short):
    ref = case(number)
    result = dict(entity=short, status="success", answer=ref["expected_answer"],
                  retrieved_scheme_ids=ref["expected_scheme_ids"], sources=ref["expected_sources"])
    metrics = score(ref, result)
    assert metrics["precision"] == metrics["recall"] == 1
    assert metrics["entity_accuracy"] == 0
    result["entity"] = ref["expected_entity"].upper() + "?"
    assert score(ref, result)["entity_accuracy"] == 1


def test_entity_formatting():
    assert entity_match("Distribution of Gypsum - Oil Seeds", "distribution  of Gypsum—Oil\u00a0Seeds.") == 1
    assert entity_match("SC/ST", "SC") == 0
    assert entity_match("Farmers Training", "Training to Farmers") == 0


def test_training_capacity_is_not_a_fee():
    assert check(14, "**Eligible for Farmers Training**\n- Farmers\n- Agricultural labourers") == 1
    assert check(14, "Farmers") == 0
    assert check(14, "Farmers and Agricultural labourers must pay ₹5000") == 0
    assert check(14, case(14)["expected_answer"].replace("50 farmers", "60 farmers")) == 0
    assert check(12, "Farmers who have offered the soil sample for testing") == 0


def test_targets_and_preference_roles():
    ref = case(15)["expected_answer"]
    assert check(15, ref.replace("limited to target", "")) == 0
    assert check(15, ref.replace("limited to target", "subject to the scheme target")) == 1
    assert check(15, ref.replace("24% flow", "24% individual subsidy")) == 0
    ref = case(16)["expected_answer"]
    districts = ref.split("Districts of ")[1].split(".")[0]
    answer = (
        "All farmers who grow maize are eligible to apply for the subsidy. "
        f"The scheme is available only in the following districts: {districts}.\n"
        "**Preference**: Small/Marginal farmers receive priority. "
        "The scheme also reserves 24% of the subsidy flow for SC/ST farmers "
        "and 20% for women farmers or women groups."
    )
    assert check(16, answer) == 1
    for altered in [answer.replace("Erode,", ""), answer.replace("receive priority", "alone may apply"),
                    answer.replace("20% for", "20% individual subsidy for")]:
        assert check(16, altered) == 0


def test_deterministic_generation_in_both_paths(monkeypatch):
    with application(True) as modules:
        memory, chat, direct, retriever = modules
        retriever.llm = SimpleNamespace(client=SimpleNamespace(create=None),
                                        async_client=SimpleNamespace(create=None))
        retriever.extract_intent = Mock()
        retriever.execute_query = Mock()
        chat.generate_answer = Mock(side_effect=AssertionError("Unexpected generation"))
        monkeypatch.delitem(sys.modules, "stream_backend", raising=False)
        for number in (17, 19, 21, 22, 23):
            ref = case(number)
            record = dict(scheme=ref["expected_entity"], source=ref["expected_sources"][0],
                          funding=ref["expected_answer"])
            def retrieve(question):
                return dict(status="success", intent="funding", entity=record["scheme"], context=[record])
            chat.retrieve = retriever.retrieve = retrieve
            backend = importlib.import_module("stream_backend")
            monkeypatch.setattr(backend, "retrieve", retrieve)
            standard = Pipeline(modules, False)(ref)
            live = Pipeline(modules, False, streaming=True)(ref)
            assert standard["answer"] == live["answer"]
            for result in [standard, live]:
                assert result["status"] == "success"
                assert result["guardrails"]["output"] == "PASSED"
                assert record["funding"] in result["answer"]
                assert result["sources"] == ref["expected_sources"]
                assert result["llm_context"] is None
                assert score(ref, result)["answer_correctness"] == 1
        chat.generate_answer.assert_not_called()
        record["funding"] = "https://example.invalid"
        assert Pipeline(modules, False)(ref)["status"] == "output_blocked"
        assert Pipeline(modules, False, streaming=True)(ref)["status"] == "output_blocked"


@pytest.mark.parametrize("message,expected", [
    ("Rate limit reached on requests per minute (RPM)", "RPM"),
    ("tokens per minute", "TPM"), ("requests per day", "RPD"),
    ("tokens per day (TPD)", "TPD"), ("Too many requests", "unknown")
])
def test_quota_detection(message, expected):
    err = RuntimeError(message)
    err.status_code = 429
    assert quota_kind(err) == expected
    row = evaluate(case(17), Mock(side_effect=err), retries=0)
    assert row["quotas"] == [expected] and row["metrics"] == {}


def test_named_checkpoint_keeps_live_history(tmp_path):
    original = tmp_path / "checkpoint_live.json"
    original.write_text("existing", encoding="utf8")
    run([case(17)], Mock(side_effect=RuntimeError()), tmp_path, "live", "mock",
        include_pending=True, checkpoint_name="separate")
    assert original.read_text(encoding="utf8") == "existing"
    assert (tmp_path / "checkpoint_live_separate.json").exists()
