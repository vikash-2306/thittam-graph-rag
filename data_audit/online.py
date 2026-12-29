"""Explicit online mode only. Never follow a redirect to an unapproved endpoint."""
import json
import time
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

from .facts import FIELDS, assess, compare, digest, fields, issue, norm, valid
from .local import now, read

HOST = "https://www.tn.gov.in"
AGENT = "ThittamAudit/1.0"


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    tmp.replace(path)


def parse(html):
    soup = BeautifulSoup(html, "html.parser")
    for node in soup.select("script,style,nav,header,footer,noscript"):
        node.decompose()
    for tr in soup.select("tr"):
        cells = [c.get_text(" ", strip=True) for c in tr.select("td,th")]
        if len(cells) >= 2:
            tr.replace_with("\n" + cells[0].rstrip(":") + ": " + " ".join(cells[1:]) + "\n")
    text = soup.get_text("\n", strip=True)
    return fields(text), digest(" ".join(text.split()))


def inspect_page(row, record, html, previous=None):
    data, fingerprint = parse(html)
    row.update(source_content_hash=fingerprint, source_publication_date=data.get("publication_date"),
               source_effective_date=data.get("effective_date"))
    if previous and previous != fingerprint:
        issue(row, "content_changed", "MEDIUM", "portal", "hash", previous, fingerprint)
    for key, a, b in data.pop("_conflicts", []):
        issue(row, "conflicting_values", "HIGH", "portal", key, a, b)
    if not data.get("scheme_name") or not any(data.get(k) for k in (
            "description", "funding_pattern", "application_process", "eligibility", "beneficiaries")):
        issue(row, "missing_content", "HIGH", "portal", "scheme_name", row["scheme_name"], data.get("scheme_name"))
        return
    if norm(data["scheme_name"]) != norm(row["scheme_name"]):
        issue(row, "name_mismatch", "HIGH", "portal", "scheme_name", row["scheme_name"], data["scheme_name"])
        return
    row["page_match"] = True
    missing = sorted(k for k in FIELDS if record.get(k) and not data.get(k))
    if missing:
        issue(row, "incomplete_page", "MEDIUM", "portal", "missing fields", missing)
    compare(row, record, data, "portal", {k for k in FIELDS if data.get(k)})
    row["complete_match"] = not missing and not any(
        i["stage"] == "portal" and i["severity"] != "LOW" for i in row["detected_issues"])
    row["supporting_evidence"].append(dict(stage="portal", observed=data))
    for k in ("validity", "deadline"):
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
            try:
                end = datetime.strptime(data.get(k) or "", fmt).date()
            except ValueError:
                continue
            if end < date.today():
                issue(row, "expired", "HIGH", "portal", k, record.get(k), data[k])
            break


class Client:
    def __init__(self, folder, delay=3, get=requests.get):
        self.folder = folder
        self.delay = max(1, delay)
        self.get = get
        self.next = 0
        self.rules = None
        self.stop = False

    def request(self, url):
        for attempt in range(3):
            time.sleep(max(0, self.next - time.monotonic()))
            try:
                with self.get(url, headers={"User-Agent": AGENT}, timeout=(5, 15),
                              allow_redirects=False, stream=True) as response:
                    status = response.status_code
                    headers = response.headers
                    body = bytearray()
                    for chunk in response.iter_content(65536):
                        body.extend(chunk)
                        if len(body) > 3000000:
                            raise ValueError("oversize")
                    text = body.decode("utf8", errors="replace")
            except (requests.Timeout, requests.ConnectionError):
                if attempt == 2:
                    raise
                self.next = time.monotonic() + max(self.delay, 2 ** attempt)
                continue
            finally:
                self.next = max(self.next, time.monotonic() + self.delay)
            if status not in (429, 500, 502, 503, 504):
                return status, headers, text
            wait = headers.get("Retry-After", "0")
            try:
                seconds = int(wait)
            except ValueError:
                try:
                    seconds = parsedate_to_datetime(wait).timestamp() - time.time()
                except (TypeError, ValueError, OverflowError):
                    seconds = 61
            if seconds > 60 or attempt == 2:
                self.stop = True
                return status, headers, text
            self.next = time.monotonic() + max(seconds, self.delay, 2 ** attempt)

    def allowed(self, url):
        if self.rules is None:
            self.rules = RobotFileParser()
            status, _, text = self.request(HOST + "/robots.txt")
            if status in (404, 410):
                self.rules.allow_all = True
            elif status == 200 and "<html" not in text.lower():
                self.rules.parse(text.splitlines())
                rate = self.rules.request_rate(AGENT)
                self.delay = max(self.delay, self.rules.crawl_delay(AGENT) or 0,
                                 rate.seconds / rate.requests if rate and rate.requests else 0)
                self.next = time.monotonic() + self.delay
            else:
                self.stop = True
                return False
        return self.rules.can_fetch(AGENT, url)

    def check(self, row, record):
        url = row["source_url"]
        row["checked_at"] = now()
        def flag(code, observed=None):
            issue(row, code, "HIGH", "portal", "source_url", url, observed)
            return assess(row)
        if not valid(url, row["scheme_id"]):
            return assess(row)
        cache = self.folder / "cache" / (digest(url) + ".json")
        old = read(cache) if cache.exists() else {}
        try:
            if old and time.time() - old["time"] < 86400:
                row.update(http_status=200, final_url=url, source_accessible=True,
                           cached=True, checked_at=old["checked_at"])
                inspect_page(row, record, old["html"], old.get("previous"))
                return assess(row)
            if not self.allowed(url):
                return flag("robots_unavailable" if self.stop else "robots_disallowed")
            status, headers, html = self.request(url)
            row.update(http_status=status, final_url=url, source_accessible=status == 200)
            if 300 <= status < 400:
                target = urlsplit(urljoin(url, headers.get("Location", "")))
                row["final_url"] = target._replace(query="", fragment="").geturl()
                home = target.hostname in {"tn.gov.in", "www.tn.gov.in"} and target.path.lower().strip("/") in (
                    "", "home", "index", "index.php", "index.html", "en", "en/home")
                return flag("homepage_redirect" if home else "unexpected_redirect", row["final_url"])
            if status in (404, 410):
                return flag("broken_source", status)
            if status != 200:
                if status in (401, 403):
                    self.stop = True
                return flag("http_error", status)
            inspect_page(row, record, html, old.get("hash"))
            if row.get("page_match"):
                save(cache, dict(time=time.time(), checked_at=row["checked_at"], html=html,
                                 hash=row["source_content_hash"], previous=old.get("hash")))
        except requests.Timeout:
            return flag("timeout")
        except requests.ConnectionError:
            return flag("connection_failure")
        except (requests.RequestException, ValueError):
            return flag("unreadable_response")
        return assess(row)
