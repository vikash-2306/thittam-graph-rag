"""Pure proposal validation and an opt-in, atomic correction ledger."""
import json
import math
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from data_audit.facts import digest
from data_audit.local import read
from correction_fields import candidate, scoped, project

DATA = Path(__file__).resolve().parent / "data"
PRIORITY = ["government_order", "department_policy", "scheme_portal",
            "government_directory", "scraped_record"]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def rank_sources(c, sources, field, as_of):
    """Rank applicable evidence only. Unknown dates still require human review."""
    choices = []
    for name in c["field_level_evidence"][field]["sources"]:
        s = sources[name]
        if s["scheme_id"] != c["scheme_id"] or s["kind"] not in PRIORITY[:3]:
            continue
        start, end = s.get("effective_date"), s.get("expiry_date")
        if start and date.fromisoformat(start) > as_of or end and date.fromisoformat(end) < as_of:
            continue
        choices.append(name)
    return sorted(choices, key=lambda n: (PRIORITY.index(sources[n]["kind"]),
                                          not bool(sources[n].get("effective_date")), n))


def validate(c, original, sources):
    updated = c["corrected_values"]
    require(c["approval_status"] == "PENDING_APPROVAL" and c["approved_by"] is None
            and c["approved_at"] is None, "Proposal metadata must remain immutable")
    require(type(c["version"]) is int and c["version"] > 0 and c["correction_id"]
            and c["correction_reason"] and c["policy_reference"], "Missing revision metadata")
    require(c["scheme_id"] == original["scheme_id"] and c["scheme_name"] == original["scheme_name"]
            and c["graph_scheme_id"] == "Scheme:" + original["scheme_id"], "Scheme mismatch")
    require(c["original_record_hash"] == digest(original), "Original record hash mismatch")
    require(updated and not set(updated).intersection({"scheme_id", "scheme_name", "source_url", "scraped_at"})
            and c["original_values"] == {k: original.get(k) for k in updated}, "Invalid original values")
    require(c["source_priority"] == PRIORITY, "Invalid authority order")
    for name in set(c["authoritative_sources"] + c["conflicting_sources"]):
        source = sources[name]
        url = urlsplit(source["url"])
        require(url.scheme == "https" and url.hostname and not url.username and source["reference"]
                and source["scheme_id"] == c["scheme_id"] and source["kind"] in PRIORITY,
                "Invalid source " + name)
        for key in ("effective_date", "expiry_date", "publication_date"):
            if source.get(key):
                date.fromisoformat(source[key])
    for key in ("effective_date", "expiry_date", "verification_date"):
        if c[key]:
            date.fromisoformat(c[key])
    for key, value in updated.items():
        if key.endswith(("_percent", "_inr")):
            require(type(value) in (int, float) and math.isfinite(value) and value > 0
                    and (not key.endswith("_percent") or value <= 100), "Invalid amount or subsidy " + key)
        if key in ("age_general", "age_special"):
            require(isinstance(value, list) and len(value) == 2 and all(type(i) is int for i in value)
                    and 0 <= value[0] <= value[1] <= 120, "Invalid age range")
        evidence = c["field_level_evidence"].get(key)
        require(evidence and evidence["claim"] == value and evidence["sources"]
                and set(evidence["sources"]) <= set(c["authoritative_sources"] + c["conflicting_sources"])
                and rank_sources(c, sources, key, date.today()), "Missing or inconsistent evidence for " + key)
    if {"maximum_project_cost_inr", "maximum_subsidy_inr", "subsidy_percent"} <= updated.keys():
        require(updated["maximum_subsidy_inr"] * 100 <= updated["maximum_project_cost_inr"]
                * updated["subsidy_percent"], "Inconsistent subsidy cap")
    result = candidate(c, original, sources) if scoped(c) else {**original, **updated}
    require(c["corrected_record_hash"] == digest(result), "Corrected record hash mismatch")
    return result


class Ledger:
    def __init__(self, folder=DATA):
        self.folder = Path(folder)
        self.path = self.folder / "correction_history.json"
        self.state = read(self.path)
        self.sources = read(self.folder / "policy_sources.json")
        records = read(self.folder / "clean_schemes.json")
        self.rows = {s["scheme_id"]: s for s in records}
        require(len(records) == len(self.rows), "Duplicate scheme ID")
        self.proposals = {}
        versions = set()
        for c in read(self.folder / "verified_overrides.json"):
            key = c["correction_id"]
            pair = (c["scheme_id"], c["version"])
            require(key not in self.proposals and pair not in versions, "Duplicate correction")
            self.proposals[key] = c
            versions.add(pair)

    def fingerprint(self, c):
        ids = c["authoritative_sources"] + c["conflicting_sources"]
        return digest([c, {k: self.sources[k] for k in ids}])

    def status(self, key):
        return next((e["status"] for e in reversed(self.state["events"]) if e["id"] == key),
                    "PENDING_APPROVAL")

    def effective(self, sid):
        """Production consumers must explicitly opt in. Never read a pending overlay."""
        active = self.state["active"].get(sid)
        if not active:
            return self.rows[sid].copy()
        key = active["id"]
        c = self.proposals[key]
        require(self.status(key) == "APPLIED" and active["fingerprint"] == self.fingerprint(c)
                and any(e["id"] == key and e["status"] == "APPROVED"
                        and e["fingerprint"] == active["fingerprint"] for e in self.state["events"]),
                "Unapproved or altered override")
        self.check_dates(c)
        result = self.reviewed_record(key)
        require(result == active["record"], "Active overlay differs from reviewed fields")
        return result

    def reviewed_record(self, key):
        c = self.proposals[key]
        original = self.rows[c["scheme_id"]]
        result = validate(c, original, self.sources)
        approval = next((e for e in reversed(self.state["events"])
                         if e["id"] == key and e["status"] == "APPROVED"), None)
        require(approval and approval["fingerprint"] == self.fingerprint(c), "No matching approval")
        if scoped(c):
            selected = approval["review"]["confirmed_fields"]
            require(approval["approval_hash"] == digest([approval["fingerprint"], approval["review"]]),
                    "Changed review")
            for name in selected:
                require(rank_sources(c, self.sources, name, date.today()), "No applicable evidence")
            result = project(c, original, self.sources, selected)
        return result

    @staticmethod
    def check_dates(c):
        today = date.today().isoformat()
        require((not c["effective_date"] or c["effective_date"] <= today) and
                (not c["expiry_date"] or c["expiry_date"] >= today), "Outside applicable period")

    def change(self, key, action, actor, review=None):
        require(actor and actor.strip(), "Named operator required")
        lock = self.folder / ".correction.lock"
        with lock.open("x"):
            pass
        try:
            current = Ledger(self.folder)
            require(current.state == self.state and current.rows == self.rows and
                    current.sources == self.sources and current.proposals == self.proposals,
                    "Concurrent change. Reload the ledger")
            state = read(self.path)
            c = self.proposals[key]
            sid = c["scheme_id"]
            prior = self.status(key)
            stamp = datetime.now(timezone.utc)
            event = dict(id=key, actor=actor.strip(), at=stamp.isoformat(), scheme_id=sid,
                         version=c["version"], status=action)
            active = state["active"]
            if action == "ROLLED_BACK":
                require(prior == "APPLIED" and active[sid]["id"] == key, "No matching active version")
                del active[sid]
            elif action == "REJECTED":
                require(prior == "PENDING_APPROVAL", "Cannot reject this version")
            else:
                result = validate(c, self.rows[sid], self.sources)
                token = self.fingerprint(c)
                event["fingerprint"] = token
                if action == "APPROVED":
                    require(prior == "PENDING_APPROVAL" and review and review.get("fingerprint") == token,
                            "Review must cover the exact proposed version")
                    selected = review.get("confirmed_fields", [])
                    require(review.get("applicability_confirmed") is True and isinstance(selected, list)
                            and selected and len(selected) == len(set(selected))
                            and set(selected) <= set(c["corrected_values"])
                            and (scoped(c) or set(selected) == set(c["corrected_values"])),
                            "Invalid field approval")
                    for name in set(c["conflicts"]).intersection(selected):
                        resolution = review.get("resolutions", {}).get(name, {})
                        require(resolution.get("source") in rank_sources(c, self.sources, name, date.today())
                                and resolution.get("reason", "").strip(), "Resolve conflict: " + name)
                    event.update(review=review, approval_hash=digest([token, review]),
                                 approved_by=actor, approved_at=event["at"],
                                 verification_date=stamp.date().isoformat())
                elif action == "APPLIED":
                    if prior == "APPLIED":
                        self.effective(sid)
                        return False
                    require(prior == "APPROVED" and sid not in active, "Approval required or overlay active")
                    approval = next(e for e in reversed(state["events"]) if e["id"] == key)
                    require(approval["fingerprint"] == token, "Evidence changed after approval")
                    self.check_dates(c)
                    result = self.reviewed_record(key)
                    active[sid] = dict(id=key, fingerprint=token, record=result)
                else:
                    raise ValueError("Invalid transition")
            state["events"].append(event)
            backup = self.folder / "correction_backups"
            backup.mkdir(exist_ok=True)
            with (backup / stamp.strftime("%Y%m%dT%H%M%S_%fZ.json")).open("x", encoding="utf8") as f:
                json.dump(dict(history=self.state, original=self.rows[sid], proposal=c, sources=self.sources), f)
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf8")
            temp.replace(self.path)
            self.state = state
            return True
        finally:
            lock.unlink()
