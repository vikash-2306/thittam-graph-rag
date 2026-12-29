"""Conservative English eligibility comparisons for the local agriculture records.

Parse roles on both sides. Never discard an unrecognized condition, polarity,
number or group just because the answer also contains a matching phrase.
"""
import re
from dataclasses import dataclass
from functools import lru_cache

from .dataset_builder import ROOT, read


@lru_cache(maxsize=1)
def district_pattern():
    graph = read(ROOT / "data/knowledge_graph.json")
    names = [re.escape(n["name"]) for n in graph["nodes"] if n["label"] == "District"]
    name = r"\b(?:" + "|".join(names) + r")\b"
    # Only sort within each geographic clause. Keep "in A but excluding B"
    # distinct from "in B but excluding A", even with the same district set.
    places = (r"\bin (?:the )?(?:following |specified )?(?:districts? (?:of )?)?"
              + name + rf"(?:\s+(?:and |or )?{name})*(?: districts?)?")
    return re.compile(name, re.I), re.compile(places, re.I)


# Group and percentage must be in the same proposition, in either order.
GROUP = r"(?:scst(?: farmers)?|women farmers(?: or women groups)?|women groups)"
PERCENT = r"\d+(?:\.\d+)?%"
FLOW = (r"(?:(?:of )?(?:the )?(?:subsidy |funds? )?"
        r"(?:flow|allocation|share|quota|reservation|earmarked|allocated|reserved|set aside))")
PAIR = re.compile(
    rf"\b(?P<number>{PERCENT}) +(?P<role>(?:{FLOW} +)?(?:is |are )?"
    rf"(?:(?:earmarked|allocated|reserved|set aside) +)?(?:for|to) +)"
    rf"(?P<recipient>{GROUP})\b(?: will be ensured)?"
    rf"|\b(?P<group>{GROUP}) +(?P<label>(?:(?:allocation|share|quota|flow|reservation) "
    rf"(?:of |is )?)?)(?P<value>{PERCENT})(?: (?P<suffix>allocation|share|flow|reservation))?"
)


@dataclass(frozen=True)
class Conditions:
    requirement: str
    districts: frozenset
    shares: tuple
    funds_required: bool
    preferences: tuple


@lru_cache(maxsize=128)
def preferred_groups(entity):
    """Verify supplemental preference labels independently of generated text."""
    graph = read(ROOT / "data/knowledge_graph.json")
    names = {node["id"]: " ".join(node["name"].casefold().split())
             for node in graph["nodes"] if node.get("name")}
    ids = [k for k, name in names.items() if k.startswith("Scheme:") and name == entity]
    if len(ids) != 1:
        return []
    return sorted(names[edge["target"]] for edge in graph["relationships"]
                  if edge["source"] == ids[0] and edge["relationship"] == "PREFERENCE_FOR")


def clean_layout(text, entity):
    """Remove Markdown and section labels, retaining the text of each condition."""
    lines = []
    for raw in text.splitlines():
        line = re.sub(r"^[\s#>*•-]+", "", raw.replace("*", "").replace("_", ""))
        line = re.sub(r"^\d+[.)]\s+", "", line).strip(" :")
        if not line:
            continue
        if entity and line.startswith("preferred groups:"):
            labels = sorted(label.strip() for label in line.split(":", 1)[1].split(","))
            if labels == preferred_groups(entity):
                continue
        if entity and re.fullmatch(
                r"(?:the )?eligibility (?:criteria|requirements) for (?:the )?[\"'\u201c]?"
                + re.escape(entity) + r"[\"'\u201d]?(?: scheme)? (?:are as follows|include the following)\.?", line):
            continue
        line = re.sub(r"^eligible (?:groups?|applicants?|beneficiaries):\s*", "", line)
        if entity and re.fullmatch(r"(?:(?:eligibility|eligible) (?:for|of) (?:the )?)?[“\"']?"
                                   + re.escape(entity) + r"[”\"']?(?: scheme)?", line):
            continue
        if re.fullmatch(r"(?:official scheme description|(?:primary |general )?eligibility"
                        r"|eligibility criteria|eligible groups|eligibility conditions)", line):
            continue
        # Source-only notes, never arbitrary text following a 'Note:' label.
        line = re.sub(r"^(?:note: )?(?:the |this )?information (?:above )?is (?:taken |based )"
                      r"(?:directly )?(?:from|on) the (?:retrieved |provided )?records[.;]\s*", "", line)
        if re.fullmatch(r"(?:further |additional )?details such as (?:application procedures|documentation)"
                        r"(?: or documentation)? are not provided in the (?:current |provided )?context\.?", line):
            continue
        if re.fullmatch(r"these are the groups (?:specified|listed) as eligible for "
                        r"(?:the |this )?(?:training )?(?:program|programme|scheme)\.?", line):
            continue
        if re.fullmatch(r"(?:no (?:other|additional) eligibility details are|these are the only "
                        r"eligibility details) available in the (?:provided |retrieved )?"
                        r"(?:context|records)\.?", line):
            continue
        lines.append(line)
    return " ".join(lines)


def training_scope(reference, answer):
    """A training cohort is not an applicant threshold or a fee.

    Project only a complete, unconditional event description. If the answer
    quotes a capacity or payment it must still agree with the full record.
    Never strip conditions such as "must", fees, availability or exclusions.
    """
    event = re.fullmatch(
        r"\d+ (?P<groups>[a-z ]+(?:\s*/\s*[a-z ]+)+?) will be trained "
        r"(?:in a cluster )?with (?:the )?financial assistance of "
        r"inr \d+(?:\.\d+)? per (?:training|session|batch)\.?", reference)
    if not event or re.search(r"\d|%|\binr\b", answer):
        return reference, answer
    groups = event["groups"].split("/")
    if any(re.search(r"\b(?:must|only|excluding|except|not|eligible|unless|if|subject)\b", g)
           for g in groups):
        return reference, answer
    # Require every group as a complete label. Do not accept "and" as an
    # obligation to belong to both categories.
    labels = sorted(g.strip() for g in groups)
    rendered = re.sub(r"\s*(?:/|,|\bor\b)\s*", " ", answer.rstrip("."))
    pattern = r"\b(?:" + "|".join(re.escape(g) for g in sorted(labels, key=len, reverse=True)) + r")\b"
    if re.sub(pattern, "", rendered).strip():
        return reference, answer
    return " / ".join(labels), " / ".join(sorted(re.findall(pattern, rendered)))


def normalize(s):
    s = re.sub(r"[\u2010-\u2015-]", " ", s)
    s = re.sub(r"(?<!\d)\.|\.(?!\d)|[,;:()\[\]\"“”]", " ", s)
    s = " ".join(s.split())
    rules = [
        (r"scheduled castes?(?: sc)?\s*(?:/|and|or)\s*scheduled tribes?(?: st)?", "scst"),
        (r"sc\s*(?:/|and|or)\s*st", "scst"),
        (r"farm women", "women farmers"),
        (r"women farmers\s*(?:/|or)\s*women(?:'s)? groups", "women farmers or women groups"),
        (r"small\s*(?:/|and|or)\s*marginal farmers", "small marginal farmers"),
        (r"(?:primary |general )?eligibility(?: criteria)?(?: for applicants)?", ""),
        (r"elligible", "eligible"),
        (r"(?:are |is )?eligible to avail (?:of )?the (?:subsidy|benefits?)(?: under this scheme)?", ""),
        (r"are eligible(?: to apply(?: for the subsidy)?)?", ""),
        (r"(?:the )?scheme is available (?:only )?in", "in"),
        (r"eligible farmers", "farmers"),
        (r"(?:those |all the |all )farmers", "farmers"),
        (r"farmers who (?:grow|cultivate) (?!and\b)(\w+)", r"\1 growing farmers"),
        (r"(?:cultivators|growers) of (\w+)", r"\1 growing farmers"),
        (r"(\w+) growers", r"\1 growing farmers"),
        (r"all (\w+) growing farmers", r"\1 growing farmers"),
        (r"farmers (?:who |must |have to )?(?:produce|producing|grow|growing) and "
         r"(?:supply|supplying|deliver|delivering)", "farmers produce and supply"),
        (r"to the department", "to department"),
        (r"seed farms? (?:with|for|of) (\w+)(?: crops?)?", r"\1 seed farms"),
        (r"pulses seed farms?", "pulse seed farms"),
        (r"farmers (?:who )?(?:raise|raising|operate|operating|maintain) "
         r"(\w+) seed farms?", r"farmers raise \1 seed farms"),
        (r"farmers (?:who )?(?:have |must )?(?:offer(?:ed)?|submitted|submit|provided|provide) "
         r"(?:a |the |their )?soil samples? for testing", "farmers submit soil sample for testing"),
        (r"(?:and |by )(?:have )?(?:paid|pay|paying) (?:the |a )?(?:prescribed )?fee of", "and pay fee"),
        (r"macro and micro nutrients?", "macro and micro nutrient"),
        (r"(?:condition|conditions) (?=availability of funds|fund availability|subject to)", ""),
        (r"(?:subject to |depending on |depends on |conditional on )?(?:the )?"
         r"(?:availability of funds|funds? availability)|(?:if|provided) funds are available", "funds_required"),
        (r"preference (?:will be |is )?(?:given to|goes to|for)|priority (?:is )?given to|preferred (?:beneficiary )?groups?", "prefer"),
        (r"(?:additional consideration|additional emphasis) not (?:a requirement|mandatory)", ""),
        (r"(?:preference )?small marginal farmers (?:are preferred|receive preference|receive priority|have priority)", "prefer small marginal farmers"),
        (r"(?:the )?scheme (?:also )?(?:reserves|earmarks|allocates) (?=\d)", ""),
        (r"(?:subject to|limited by|limited to) (?:the )?(?:scheme )?targets?", "limited to target"),
    ]
    for pattern, replacement in rules:
        s = re.sub(r"\b(?:" + pattern + r")\b", replacement, s)
        s = " ".join(s.split())
    return s


def conditions(text):
    s = normalize(text)
    shares = []

    # An allocation verb/noun can govern coordinated percentages. Propagate
    # only across the explicit conjunction, never across unrelated claims.
    s = re.sub(rf"({PERCENT} {FLOW} for {GROUP}) and ({PERCENT}) for (?={GROUP}\b)",
               r"\1 \2 allocated for ", s)

    def pair(match):
        amount = match["number"] or match["value"]
        group = match["recipient"] or match["group"]
        role = match["role"] or match["label"] or match["suffix"] or ""
        explicit = role.strip() not in {"", "for", "to"}
        shares.append((group, amount, "allocation" if explicit else "unspecified"))
        return " "

    s = PAIR.sub(pair, s)
    preferences = tuple(re.findall(r"\bprefer (small marginal farmers)\b", s))
    s = re.sub(r"\bprefer small marginal farmers\b", " ", s)
    funds = "funds_required" in s.split()
    s = re.sub(r"\bfunds_required\b", " ", s)

    district, locations = district_pattern()
    names = frozenset(district.findall(s))
    def ordered_places(match):
        return "in " + " ".join(sorted(set(district.findall(match[0]))))

    s = locations.sub(ordered_places, s)
    return Conditions(" ".join(s.split()), names, tuple(sorted(shares)), funds, preferences)


def differences(reference, answer):
    want, got = conditions(reference), conditions(answer)
    problems = []
    # Numeric equality alone cannot distinguish a group allocation from a
    # personal benefit. "Subsidy flow" is distinct from "24% subsidy".
    rate = (r"\d+(?:\.\d+)?%\s+(?:individual |personal )?subsid(?:y|ies)\b(?! flow| allocation)"
            r"|\bsubsidy (?:rate )?(?:of |is |at )?\d+(?:\.\d+)?%")
    if re.search(rate, normalize(answer)) and not re.search(rate, normalize(reference)):
        problems.append("unsupported subsidy rate")
    if want.districts != got.districts:
        problems.append("district coverage")
    if want.funds_required != got.funds_required:
        problems.append("fund availability")
    if ("limited to target" in want.requirement) != ("limited to target" in got.requirement):
        problems.append("participation target restriction")
    if want.preferences != got.preferences:
        problems.append("preference groups")
    if want.shares != got.shares:
        problems.append("percentage/group or allocation role")
    if want.requirement != got.requirement:
        problems.append("eligibility conditions or unsupported wording")
    return problems
