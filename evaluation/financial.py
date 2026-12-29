"""Conservative normalization of funding clauses after currency normalization."""
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class FundingTerms:
    # The residual clause keeps the position of every fact. Swapping two
    # amounts between a cap and a grant must not compare as the same set.
    payments: tuple
    durations: tuple
    conditions: str


def _extract(text):
    payments = []
    durations = []

    def payment(match):
        payments.append(match.groups())
        return "<payment>"

    def duration(match):
        durations.append(match.groups())
        return "<duration>"

    text = re.sub(r"\binr (\d+(?:\.\d+)?)(?: per ([a-z]+)"
                  r"(?: of (\d+) (farmers?|participants?|people))?)?\b", payment, text)
    text = re.sub(r"\b(\d+(?:\.\d+)?) (day|month|year)s?\b", duration, text)
    return FundingTerms(tuple(payments), tuple(durations), text)


def _remove_subject(text, scheme):
    # Strip only the named scheme, never an arbitrary prefix up to the first number.
    if scheme:
        text = re.sub(r"^(?:(?:the )?(?:subsidy|funding) for )?(?:the )?"
                      + re.escape(scheme) + r"(?: scheme)?(?=\s|:|$)", "", text).strip(" :")
        # A purpose suffix may repeat the activity and topic in the title.
        # Keep any extra words, restrictions or numbers for strict comparison.
        activity, sep, topic = scheme.partition(" on ")
        if sep and activity and topic and not re.search(r"\d", scheme):
            suffix = " for " + activity.split()[0] + " on " + topic
            text = text.removesuffix(suffix)
    return text


def terms(text, scheme):
    text = re.sub(r"[\u2010-\u2015]", "-", text.strip().rstrip("."))
    text = _remove_subject(text, re.sub(r"[\u2010-\u2015]", "-", scheme))
    text = re.sub(r"\s+-\s+", " ", text)
    text = re.sub(r"^funding details:\s*", "", text)
    text = re.sub(r"^(?:the scheme )?(?:provides |offers |is )?", "", text)
    text = re.sub(r"^(?:a |an |the )?(?:subsidy|funding(?: details)?|provision|grant|assistance)"
                  r"(?: of| is)?\s*:?\s+", "", text)
    text = re.sub(r"^(?:a |an )(?=\d)", "", text)
    text = re.sub(r"(?<=%) (?:subsidy|discount|rebate) (?=on |of )", " ", text)
    text = re.sub(r"(?<=%) (?:on|of) (?:the )?cost of ", " of cost of ", text)
    text = re.sub(r"^(\d+(?:\.\d+)?%) of (?:the )?cost$", r"\1", text)
    text = re.sub(r"\bper batch (?:with|comprising) (\d+)", r"per batch of \1", text)
    text = re.sub(r"\bfor (?:a |an )?(\d+) (day|month|year)s?"
                  r"(?: (?:training )?(?:session|visit|course|programme|program|training))?\b",
                  r"for \1 \2", text)
    text = re.sub(r"\b(?:subject to (?:a )?maximum of|limited to|capped at|"
                  r"(?:with )?(?:a )?(?:maximum|cap) of|up ?to)\b", "cap", text)
    text = re.sub(r"\bwhichever is (?:lower|lesser)\b", "whichever is less", text)
    text = re.sub(r"\bcommence\s*-\s*ment\b", "commencement", text)
    text = re.sub(r"\b(?:starting |beginning )?from\b", "from", text)
    text = re.sub(r"\b(?:production start date|date production starts)\b", "date of commencement of production", text)
    text = re.sub(r"\bpower connection date\b", "date of power connection", text)
    text = re.sub(r"\bthe date of\b", "date of", text)
    text = re.sub(r"[,:;]", " ", text)
    text = " ".join(text.split())
    # Keep BOTH dates and the rule for choosing between them.
    later = re.fullmatch(r"(.+ from) (?:the )?later of (.+?) (?:or|and) (.+)", text)
    if later:
        text = f"{later[1]} {later[2]} or {later[3]} whichever is later"
    dates = re.fullmatch(r"(.+ from) (date of .+?) or (date of .+?) whichever is later", text)
    if dates:
        text = dates[1] + " " + " or ".join(sorted(dates.groups()[1:])) + " whichever is later"
    # A percentage compared with a currency ceiling is a minimum, not
    # an unconditional payment of the ceiling.
    lower = re.fullmatch(r"(?:the )?(?:lower|lesser) of (.+?%) (.+) and (inr .+)", text)
    if lower:
        text = f"{lower[1]} {lower[2]} cap {lower[3]} whichever is less"
    text = re.sub(r"\bor (?=inr .+ whichever is less$)", "cap ", text)
    return _extract(text)
