import json
from unittest.mock import MagicMock

import pytest
import requests

from data_audit.facts import assess, canonical, fields, valid
from data_audit.local import audit, check, projection, snapshot
from data_audit.online import Client, inspect_page
from run_data_audit import cell, online, report

URL = "https://www.tn.gov.in/scheme_details.php?id=abc"
S = dict(scheme_name="Sample", source_url=URL, scheme_id="abc", department="Industry",
         funding_pattern="25% subsidy capped at Rs.3.75 lakh", beneficiaries="Workers",
         description="Workers only", eligibility="Age 18 to 35", application_process="Apply online")
HTML = """<table><tr><th>Scheme Title/Name</th><td>Sample</td></tr></table>
<p>Concerned Department: Industry</p><p>Funding Pattern: 25% subsidy capped at ₹3,75,000</p>
<p>Beneficiaries: Workers</p><p>Description: Workers only</p>
<p>Eligibility criteria: Age 18 to 35</p><p>How To avail: Apply online</p>"""


def codes(row):
    return {i["code"] for i in row["detected_issues"]}


def test_fields_duplicates_and_types():
    assert not codes(check(S, [S]))
    bad = dict(S, department=None, description=[], funding_pattern=" ")
    assert {"duplicate_id", "duplicate_name", "missing_required", "invalid_type",
            "missing_information"} <= codes(check(bad, [bad, S]))
    assert fields("Organisation Name: Department\nScheme Details:\n")["organisation"] == "Department"
    assert not valid(URL + "&next=evil", "abc")
    assert not valid(URL.replace("tn.gov.in", "tn.gov.in.evil"), "abc")
    assert not valid(URL, "def")


@pytest.mark.parametrize("value", ["Rs.3.75 lakh", "INR 375000", "₹3,75,000", "Rs 375,000/-"])
def test_money(value):
    assert canonical(value) == "inr 375000"
    assert canonical("25% subsidy") != canonical("25 percent allocation")
    assert canonical("project limit " + value) != canonical("subsidy cap " + value)


def test_comparisons():
    row = check(S, [S])
    inspect_page(row, S, HTML)
    assert assess(row)["verification_status"] == "SOURCE_MATCH_ONLY"
    before = row["source_content_hash"]
    row = check(S, [S])
    inspect_page(row, S, HTML.replace("Industry", "Other").replace("35</p>", "36</p>")
                 .replace("25% subsidy", "25% allocation"), before)
    assert {"department_mismatch", "eligibility_difference", "funding_discrepancy",
            "content_changed"} <= codes(row)
    assert assess(row)["verification_status"] == "CONFLICTING_INFORMATION"
    row["verification_status"] = "VERIFIED"
    assert assess(row)["verification_status"] != "VERIFIED"
    assert row["source_effective_date"] is None and row["last_verified_at"] is None


def fake(status, text="", location=""):
    response = MagicMock(status_code=status, headers={"Location": location})
    response.__enter__.return_value = response
    response.iter_content.return_value = [text.encode()]
    return response


@pytest.mark.parametrize("responses,expected", [
    ([fake(302, location="/")], "homepage_redirect"),
    ([fake(301, location="https://example.org/")], "unexpected_redirect"),
    ([fake(404)], "broken_source"), ([fake(403)], "http_error"),
    ([fake(200, "Welcome")], "missing_content"),
    ([fake(200, HTML.replace("Sample", "Other"))], "name_mismatch"),
    ([requests.Timeout()] * 3, "timeout"),
    ([requests.ConnectionError()] * 3, "connection_failure"),
    ([fake(503)] * 3, "http_error"),
])
def test_mocked_sources(tmp_path, monkeypatch, responses, expected):
    monkeypatch.setattr("data_audit.online.time.sleep", lambda _: None)
    get = MagicMock(side_effect=[fake(200, "User-agent: *\nAllow: /"), *responses])
    row = Client(tmp_path, get=get).check(check(S, [S]), S)
    assert expected in codes(row)
    assert get.call_count == len(responses) + 1
    assert not get.call_args.kwargs["allow_redirects"]
    assert row["verification_status"] != "VERIFIED"


def test_robots_and_cache(tmp_path, monkeypatch):
    monkeypatch.setattr("data_audit.online.time.sleep", lambda _: None)
    get = MagicMock(side_effect=[fake(200, "User-agent: *\nDisallow: /")])
    assert "robots_disallowed" in codes(Client(tmp_path, get=get).check(check(S, [S]), S))
    get = MagicMock(side_effect=[fake(404), fake(200, HTML)])
    client = Client(tmp_path, get=get)
    client.check(check(S, [S]), S)
    assert client.check(check(S, [S]), S)["cached"]
    assert get.call_count == 2


def test_resume_and_export(tmp_path):
    client = MagicMock(stop=False)
    rows = [check(S, [S]), check(S, [S])]
    client.check.side_effect = [assess(rows[0]), KeyboardInterrupt()]
    with pytest.raises(KeyboardInterrupt):
        online(rows, [S, S], tmp_path, 2, client=client)
    client.check.side_effect = [assess(rows[1])]
    completed, ok = online(rows, [S, S], tmp_path, 2, resume=True, client=client)
    assert ok and len(completed) == 2 and client.check.call_count == 3
    report(completed, {}, "online", ok, tmp_path)
    assert next(tmp_path.glob("*.csv")).read_bytes().startswith(b"\xef\xbb\xbf")
    assert cell(" \t=HYPERLINK()").startswith("'")
    assert json.loads(next(tmp_path.glob("audit_*.json")).read_text())["summary"]["verified"] == 0


def test_database_read_only():
    driver, tx = MagicMock(), MagicMock()
    driver.session.return_value.__enter__.return_value.execute_read.side_effect = lambda fn: fn(tx)
    tx.run.side_effect = [[{"node": {"id": "Scheme:abc"}, "labels": ["TNSchemeKG", "Scheme"]}], []]
    graph = snapshot(driver)
    driver.session.assert_called_once_with(default_access_mode="READ")
    assert len(tx.run.call_args_list) == 2
    for call in tx.run.call_args_list:
        assert call.args[0].startswith("MATCH ") and " RETURN " in call.args[0]
        assert not set(call.args[0].split()) & {"MERGE", "CREATE", "DELETE", "SET", "REMOVE"}
    graph["relationships"].append(dict(source="Scheme:abc", relationship="BENEFITS", target="missing"))
    row = check(S, [S])
    projection(row, graph, "mock")
    assert "invalid_relationship" in codes(row)


def test_manual_review_requires_both_hashes_and_current_order():
    row = check(S, [S])
    inspect_page(row, S, HTML.replace("₹3,75,000", "Rs.3.75 lakh"))
    row.update(final_url=URL, http_status=200)
    row["manual_evidence"] = dict(all_facts_confirmed=True, page_reference="p. 3",
        order_url="https://www.tn.gov.in/example.pdf", effective_from="2020-01-01",
        valid_through="2099-01-01", verified_at="2024-01-02T00:00:00+00:00",
        source_content_hash=row["source_content_hash"], record_hash=row["record_hash"])
    assert assess(row)["verification_status"] == "VERIFIED"
    row["record_hash"] = "changed"
    assert assess(row)["verification_status"] != "VERIFIED"
    row["record_hash"] = row["manual_evidence"]["record_hash"]
    row["manual_evidence"]["valid_through"] = "2024-01-03"
    assert assess(row)["verification_status"] != "VERIFIED"


def test_offline_audit_consistency():
    rows, records, _ = audit()
    assert len(rows) == len(records)
    assert all(row["http_status"] is None and row["manual_review_required"] for row in rows)
    assert not any(e.get("field") == "expected_answer" and e["stage"] == "clean vs EVAL_050"
                   for row in rows for e in row["supporting_evidence"])
    assert not any(e["stage"] == "entities vs extraction" and
                   sorted(map(str.casefold, e["observed"])) == sorted(map(str.casefold, e["stored"]))
                   for row in rows for e in row["supporting_evidence"])
