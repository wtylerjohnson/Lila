"""Local seller feedback suggestions. A match is never an approved observation."""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date

from .pursuit_memory import ORGANIZATION, key


@dataclass(frozen=True)
class Candidate:
    kind: str
    quote: str
    line: int
    speaker: str = ""
    organization: str = ""
    expires_on: date | None = None


# Match a positive statement, not an isolated keyword. Exact quotes are kept
# separately from the normalized text used for recognition.
_SUBJECT = r"(?:we|i|(?:our|my|the) (?:federal |account |sales )?team)"
_ITEM = r"(?:this|it|that|the (?:deal|opportunity|requirement|rfi|rfp|bid|program|pursuit|purchase|project|procurement))"
_PARTNER = r"(?:(?:delivery|implementation|services?|teaming|channel|reseller|integration) )?partner"
_RULES = {
    "known": (
        rf"{_SUBJECT}(?:'ve|'re|'m| have| had| are| am| were| was)? (?:already )?(?:been )?"
        rf"(?:tracking|pursuing|working(?: on)?|following|aware of|know about|knew about) {_ITEM}"
        rf"|{_ITEM}(?: is|'s| was) (?:already )?(?:in (?:our|my) pipeline|on (?:our|my) radar)"
    ),
    "registered": (
        rf"{_SUBJECT}(?:'ve| have| had)? (?:already )?(?:have|got|secured|selected) (?:a |an |our )?registered {_PARTNER}"
        rf"|(?:our |the |my ){_PARTNER} (?:is |has been )(?:already )?registered"
        rf"|{_SUBJECT}(?:'ve| have)? (?:already )?(?:have|got) (?:a |our ){_PARTNER} (?:already )?registered"
        rf"|(?:{_SUBJECT}(?:'re| are)|and are) (?:already )?(?:working|partnering|responding|teaming|bidding|preparing (?:our|the) response) with (?:a |our )registered {_PARTNER}"
        r"|(?:deal|partner) registration (?:is |has been )(?:already )?(?:approved|confirmed|complete|in place)"
        r"|(?:our |the |a )partner (?:has )?(?:already )?registered (?:this|the deal|it)"
    ),
    "installed": (
        r"(?:it|this|the product|the software|the system|the solution|our product|our software) "
        r"(?:is|was|has been) (?:already )?(?:installed|deployed|in production)"
        r"|(?:we|they|the agency|the customer) (?:already )?have (?:it|this|the product|the software) (?:installed|deployed)"
        r"|(?:we|they|the agency|the customer) (?:have )?already (?:installed|deployed) (?:it|this|the product|the software)"
    ),
    "partner_needed": (
        rf"{_SUBJECT}(?:'re| are)? (?:still )?(?:need|require|looking for|seeking) (?:a |an ){_PARTNER}"
        rf"|(?:a |an ){_PARTNER} is (?:still )?(?:needed|required)"
    ),
    "meeting": (
        rf"{_SUBJECT}(?:'m|'re| am| are| will be|'ll be) (?:going to be )?(?:meeting|training|briefing|visiting)"
        rf"|{_SUBJECT}(?:'ll| will| am scheduled to| are scheduled to) (?:meet|train|brief|visit)"
        rf"|{_SUBJECT}(?:'ve| have)? (?:have|got|scheduled|booked|set up) (?:a |an )?(?:meeting|call|training|briefing|session|demo)"
        r"|(?:meeting|training|briefing|demo|call) (?:with .{1,80}? )?is (?:scheduled|confirmed|booked|set)"
    ),
    "relationship": (
        rf"{_SUBJECT}(?:'ve| have)? (?:already )?(?:have|got|maintain) (?:a |an )?"
        r"(?:(?:working|existing|good|close|direct|strong) )?(?:relationship|connection|contact|contacts|inroads) (?:at|with|into|to)"
        rf"|{_SUBJECT} (?:already )?know (?:people|someone|a person|the team|the lead|the owner) (?:at|with|inside)"
    ),
    "route_blocked": (
        r"(?:declined (?:our |the |to |this )?(?:bid|participate|partner|discussion|request|supplier|team|invitation|introduction)"
        r"|turned us down|passed on this|ruled out (?:bidding|participating))"
    ),
    "stopped": (
        rf"{_SUBJECT}(?:'ve| have)? (?:stopped pursuing|dropped|abandoned|closed) {_ITEM}"
        rf"|{_SUBJECT}(?:'ve| have)? decided (?:to stop pursuing|against pursuing) {_ITEM}"
    ),
}
_PATTERNS = {kind: re.compile(rf"\b(?:{rule})\b") for kind, rule in _RULES.items()}
_UNCERTAIN = re.compile(
    r"\?|\b(?:if|unless|whether|maybe|possibly|might|may well|may have|could|would|should|"
    r"probably|potentially|apparently|hearsay|suppose|imagine|heard|thought|think|"
    r"hope|hoping|want to|trying to|plan to|planning to|believe|unsure|uncertain|"
    r"verify|confirm whether|hypothetically|conditional|used to|previously|"
    r"but|except|pending|instead of|formerly|claimed|rumor|suggest|assuming|"
    r"can you|do you|can we|are we|do we|did we|is there|what if|"
    r"for example|asking|assume|pretend|said that|not sure|may need|may be|"
    r"check if|quote|supposed to|reportedly|unlikely|mistakenly)\b"
)
_NEGATIVE = re.compile(
    r"\b(?:no|not|never|none|neither|without|cannot|cancel(?:l)?ed|postponed|"
    r"fell through|withdrew|withdrawn|rescinded|revoked|expired|rejected|denied|rescheduled|yesterday|last week)\b|n't\b"
)
_CORRECTION = re.compile(
    r"^(?:actually|correction|sorry|scratch that|disregard|i was wrong|i misspoke|"
    r"that(?:'s| is| was) (?:wrong|incorrect|false|untrue|no longer|not)|"
    r"(?:we|i) (?:do not|don't|no longer)(?=[.!]?$))\b"
)
_HEADER = re.compile(
    r"^(?:from|to|cc|bcc|sent|date|subject|reply-to|message-id|re|fw|fwd|title|attendees):",
    re.IGNORECASE,
)
_BOUNDARY = re.compile(
    r"^(?:on .{1,500}wrote:|(?:-+\s*)?(?:begin )?(?:original message|forwarded message)|"
    r"--$|sent from my |unsubscribe\b|confidentiality notice|(?:best regards|regards|thanks|sincerely|best)[,!]?$)",
    re.IGNORECASE,
)
_TIME = r"\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?"
_SPEAKER = re.compile(
    rf"^(?:\[?{_TIME}(?:\s*[-–]\s*{_TIME})?\]?\s*(?:-\s*)?)?"
    rf"(?:(?P<name>[^\W\d_][\w .'-]{{0,55}}?)\s*(?:\[?{_TIME}\]?\s*)?:\s+)?"
)
_MONTHS = {
    name.lower(): i
    for names in (calendar.month_name, calendar.month_abbr)
    for i, name in enumerate(names)
    if name
}
_MONTH = r"(?:" + "|".join(_MONTHS) + r")\.?"
_DATE = re.compile(
    rf"\b(?:\d{{4}}-\d{{2}}-\d{{2}}|{_MONTH} \d{{1,2}}(?:st|nd|rd|th)?,? \d{{4}}"
    rf"|\d{{1,2}} {_MONTH} \d{{4}})\b"
)


def _meeting_date(body: str) -> date | None:
    # An explicit proposal deadline or date range is not a meeting date.
    matches = _DATE.findall(body)
    if len(matches) != 1 or re.search(
        r"\b(?:before|after|until|during|between|from|or|by|due|deadline|closes|"
        r"submission|tomorrow|next week|next month|instead)\b",
        body,
    ):
        return None
    value = matches[0]
    try:
        if "-" in value:
            return date.fromisoformat(value)
        first, second, year = value.replace(".", "").replace(",", "").split()
        month, day = (second, first) if first.isdigit() else (first, second)
        return date(int(year), _MONTHS[month], int(day.rstrip("stndrh")))
    except ValueError:
        return None


def _statements(text: str, medium: str):
    seen_content = False
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith(">"):
            continue
        if medium == "email":
            if _BOUNDARY.match(line) or (
                seen_content and line.lower().startswith("from:")
            ):
                break
            if _HEADER.match(line):
                continue
        seen_content = True
        prefix = _SPEAKER.match(line) if medium == "transcript" else None
        speaker = (prefix["name"] or "").strip() if prefix else ""
        offset = prefix.end() if prefix else 0
        # Preserve the original label and time in the first quotation.
        parts = re.split(
            r"(?<=[?!;])\s+|(?<!\b[A-Z]\.)(?<=\.)\s+(?=[^\d])", line[offset:]
        )
        for index, part in enumerate(parts):
            quote = (line[:offset] + part if not index else part).strip()
            if part and len(quote) <= 800:
                yield number, speaker, quote, key(part).replace("’", "'")


def _mentions(name: str, body: str) -> bool:
    return bool(
        name
        and name in body
        and re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", body)
    )


_RETRACTIONS = {
    "registered": r"partner|registration|registered|fell through",
    "known": r"tracking|pursuing|working (?:on )?(?:it|this)",
    "installed": r"installed|deployed",
    "partner_needed": r"need (?:a |an )?.{0,30}partner",
    "meeting": r"meeting|training|call|scheduled|cancel(?:l)?ed|postponed|rescheduled",
    "relationship": r"relationship|access|contacts?",
    "route_blocked": r"declined|turned us down|passed on|tried",
    "stopped": r"stopped|dropped|abandoned|withdrawn",
}


def _retracted(kind: str, following: str) -> bool:
    if _CORRECTION.match(following):
        return True
    pattern = _RETRACTIONS.get(kind)
    return bool(
        pattern and _NEGATIVE.search(following) and re.search(pattern, following)
    )


def _kinds(body: str, agency: str, organization: str):
    if _UNCERTAIN.search(body):
        return
    # Negative assertions require their own, explicitly scoped matches.
    if _NEGATIVE.search(body):
        if re.fullmatch(rf"{_ITEM} is (?:a )?no[- ]bid[.!]?", body) or re.fullmatch(
            r"(?:we|i)(?:'ve| have)? (?:decided not to bid|will not bid|won't bid|are not bidding)(?: on this)?[.!]?",
            body,
        ):
            yield "stopped"
        elif (
            organization
            and not body.startswith(("i ", "we "))
            and re.fullmatch(
                r"(?:the )?"
                + re.escape(key(organization))
                + r" (?:is not bidding|won't bid|will not bid|declined to bid)[.!]?",
                body,
            )
        ):
            yield "route_blocked"
        elif re.fullmatch(
            r"(?:i (?:do not|don't|no longer) cover "
            + re.escape(agency)
            + r"|"
            + re.escape(agency)
            + r" is (?:not in|not|no longer in) my territory)[.!]?",
            body,
        ):
            yield "excluded"
        return
    if re.fullmatch(
        re.escape(agency) + r" is outside (?:of )?my territory[.!]?",
        body,
    ):
        yield "excluded"
    for kind, pattern in _PATTERNS.items():
        if kind == "registered" and re.search(
            r"\b(?:course|training|conference|webinar|seminar|event|class|attend|sam\.gov|"
            r"registered (?:as|in|on|for) (?:a |an |the )?(?:sam|portal|system|vendor|small business))\b",
            body,
        ):
            continue
        if kind == "route_blocked" and body.startswith(("i declined", "we declined")):
            continue
        if kind == "meeting" and re.search(
            r"\b(?:(?:meet|meeting) (?:our |the |their |all |response )*(?:deadline|goal|requirements?|quota|target)s?"
            r"|(?:meeting|call|training|briefing|demo) (?:request|invite|invitation|proposal|materials?|software))\b",
            body,
        ):
            continue
        if pattern.search(body):
            yield kind


def _route(kind: str, body: str, organization: str) -> str:
    # A named company can be the topic rather than the participant.
    if not organization or kind not in ORGANIZATION:
        return ""
    name = re.escape(key(organization))
    if kind == "route_blocked":
        linked = rf"{name} (?:has |already )?(?:declined|turned|passed|ruled|is not|won't|will not)"
    elif kind == "relationship":
        linked = rf"(?:at|with|inside) (?:the )?{name}"
    else:
        linked = (
            r"(?:meeting|training|briefing|visiting|call|session|demo|train|meet|brief|visit)"
            r" (?:scheduled |booked )?(?:with |at |for )?(?:a (?:group|bunch) of |some |the )?"
            + name
        )
    return organization if re.search(r"(?<!\w)" + linked + r"(?!\w)", body) else ""


def extract(
    text: str,
    *,
    medium: str,
    routes: tuple[str, ...],
    ae: str,
    agency: str,
    observed_on: date,
) -> tuple[Candidate, ...]:
    """Find explicit observations for manual review. Never infer a sender or a date."""
    if medium not in {"email", "transcript"} or len(text) > 100_000:
        raise ValueError("Use an email or transcript of up to 100,000 characters.")
    names = {key(org): org for org in routes if org.strip()}
    statements = list(_statements(text, medium))
    found = {}
    for index, (line, speaker, quote, body) in enumerate(statements):
        following = statements[index + 1][3] if index + 1 < len(statements) else ""
        mentioned = [org for name, org in names.items() if _mentions(name, body)]
        organization = mentioned[0] if len(mentioned) == 1 else ""
        for kind in _kinds(body, key(agency), organization):
            if _retracted(kind, following):
                continue
            # Another attendee's "we" is not the selected seller's team.
            if (
                (
                    kind
                    in {
                        "meeting",
                        "relationship",
                        "excluded",
                        "route_blocked",
                        "stopped",
                    }
                    or re.search(r"\b(?:i|we|us|my|our)\b", body)
                )
                and speaker
                and key(speaker) not in {key(ae), key(ae).split(" ")[0]}
            ):
                continue
            expiry = _meeting_date(body) if kind == "meeting" else None
            if expiry and expiry < observed_on:
                continue
            org = _route(kind, body, organization)
            candidate = Candidate(kind, quote, line, speaker, org, expiry)
            found.setdefault((kind, speaker, quote), candidate)
    return tuple(found.values())
