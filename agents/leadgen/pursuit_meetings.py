"""Read-only meeting plans over a single private customer and scope.

Access names an organization and a date. Only a current assessment can
establish the link between that organization and a buying decision.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date

from .pursuit_inputs import Contact, Decision
from .pursuit_memory import ACCESS, Conflict, Event, Memory, digest, key, routes_for
from .qualify import _named


@dataclass(frozen=True)
class Meeting:
    id: str
    organization: str
    day: date
    event_ids: tuple[str, ...]


@dataclass(frozen=True)
class Topic:
    decision: Decision
    ask: str
    why: str
    owner: str
    contact: Contact | None = None


@dataclass(frozen=True)
class Hold:
    decision: Decision
    reason: str


@dataclass(frozen=True)
class Brief:
    meeting: Meeting
    agenda: tuple[Topic, ...]
    held: tuple[Hold, ...]


def meeting_key(book: Memory, ae: str, organization: str, day: date) -> str:
    """Keep identity independent of the capture order, notes and run ID."""
    return digest(
        [
            "meeting.v1",
            book.client,
            book.scope,
            key(ae),
            key(organization),
            day.isoformat(),
        ]
    )


def meetings(book: Memory, *, ae: str, today: date) -> tuple[Meeting, ...]:
    """Upcoming first, then the past 30 days in reverse order for debrief only."""
    withdrawn = {
        e.target_id
        for e in book.events
        if e.kind == "withdraw" and e.observed_on <= today
    }
    groups: dict[str, list[Event]] = {}
    for e in book.events:
        if (
            e.kind == "meeting"
            and key(e.ae) == key(ae)
            and e.observed_on <= today
            and e.id not in withdrawn
            and (today - e.expires_on).days <= 30
        ):
            mid = meeting_key(book, ae, e.organization, e.expires_on)
            groups.setdefault(mid, []).append(e)
    result = [
        Meeting(
            mid,
            " ".join(rows[0].organization.split()),
            rows[0].expires_on,
            tuple(e.id for e in rows),
        )
        for mid, rows in groups.items()
    ]
    return tuple(
        sorted(
            result,
            key=lambda m: (
                m.day < today,
                abs((m.day - today).days),
                key(m.organization),
            ),
        )
    )


_HOLDS = {
    "Stopped": "The team stopped this pursuit.",
    "Assigned elsewhere": "Assigned to another seller.",
    "Reassign": "This agency is outside this seller’s territory.",
    "Partner protected": "A partner is registered. Confirm the remaining scope with the account owner before another introduction.",
    "Find another route": "The seller already tried this route. Identify another organization.",
    "Advanced": "Confirm the next buying milestone and its owner first.",
    "Follow up": "Review the decision-maker’s answer before another introduction.",
    "Follow-up due": "Complete the outstanding meeting follow-up first.",
    "Awaiting outcome": "Record the result of the previous action first.",
}


def hold_reason(d: Decision, organization: str, through: date) -> str:
    # A date-only meeting cannot establish that it precedes a deadline on
    # that same day. The last day of a projected window is inclusive.
    if d.deadline and d.deadline <= through:
        return f"The deadline is {d.deadline}. Confirm a new buying decision before proceeding."
    if d.window_end and d.window_end < through:
        return f"The projected window ends on {d.window_end}. Refresh the forecast."
    if d.blocked:
        return d.blocked
    if re.search(
        r"\b(hold|watch|closed|excluded|rejected|unscreened|stopped|retired|invalidated|no bid)\b",
        key(d.status).replace("_", " "),
    ):
        return f"The current assessment lists this as {d.status}. Review it before a meeting ask."
    if not _named(organization) or key(organization) not in {key(r) for r in d.routes}:
        return "The assessment does not establish this organization’s role in the decision."
    if not any(_named(ref) for ref in d.evidence) or not _named(d.requirement):
        return "Verify the buyer requirement and its source first."
    if not _named(d.title) or not _named(d.agency):
        return "Confirm the buyer and decision first."
    return ""


def _history(book: Memory, meeting: Meeting, day: date) -> list[Event]:
    """Access establishes the session. It cannot clear a pending decision."""
    org = key(meeting.organization)
    sources = set(meeting.event_ids)
    results = {e.id for e in book.events if e.meeting_id == meeting.id}
    return sorted(
        (
            e
            for e in book.current(day)
            if e.id not in results
            and e.done_for not in results
            and (e.kind not in ACCESS or e.id in sources)
            and (e.kind not in {"route", "route_blocked"} or key(e.organization) == org)
        ),
        key=lambda e: (e.kind not in ACCESS, e.observed_on),
    )


def question(d: Decision, ask: str) -> str:
    """Keep one route-specific question, never the underlying event notes."""
    ask = " ".join(ask.split())
    if (
        ask.endswith("?")
        and ask.count("?") == 1
        and not re.search(r"@|://", ask)
        and 4 <= len(ask.split()) <= 60
        and ask != f"Who owns the technical decision for {d.title}?"
    ):
        return ask
    title = " ".join(d.title.replace("?", " ").split()).rstrip(".")
    agency = " ".join(d.agency.replace("?", " ").split())
    return f"Who at {agency} can confirm the requirements for {title}?"


def route_contacts(d: Decision, organization: str) -> tuple[Contact, ...]:
    return tuple(
        p
        for p in d.contacts
        if key(p.organization) == key(organization)
        and _named(p.source_url)
        and _named(p.name)
    )


def _why(d: Decision, meeting: Meeting, owner: str) -> str:
    if d.deadline:
        clock = f"Deadline {d.deadline}."
    elif d.window_end:
        clock = f"Projected window through {d.window_end}."
    else:
        clock = "No confirmed deadline."
    path = d.contacts[0].name if d.contacts else "An assessed route"
    assignment = "Assigned to you." if owner else "Unassigned."
    return f"{clock} {path} at {meeting.organization}. {assignment}"


def brief(
    decisions: tuple[Decision, ...],
    book: Memory,
    *,
    ae: str,
    today: date,
    meeting_id: str,
) -> Brief:
    """Rank firm deadlines first, then projections, then undated work.

    Within each date, prefer a verified contact and then an assigned owner.
    Reconstruct elapsed sessions from then-active observations and current
    assessment gates. Answers to this session belong to the debrief, not its plan.
    """
    from .pursuit_plays import _applies, _choose

    if len({d.id for d in decisions}) != len(decisions):
        raise ValueError("Ambiguous decision identity.")
    meeting = next(
        (m for m in meetings(book, ae=ae, today=today) if m.id == meeting_id), None
    )
    if meeting is None:
        raise Conflict("This meeting is unavailable for this seller and date.")
    org = key(meeting.organization)
    sources = set(meeting.event_ids)
    active = _history(book, meeting, min(today, meeting.day))
    current = _history(book, meeting, today) if today > meeting.day else []
    captured = {e.decision_id for e in active if e.id in sources}
    topics, held = [], []
    for d in sorted(decisions, key=lambda d: (key(d.agency), key(d.title), d.id)):
        if d.id not in captured and org not in {
            key(r) for r in routes_for(d, active, ae)
        }:
            continue
        reason = hold_reason(d, meeting.organization, max(meeting.day, today))
        if reason:
            held.append(Hold(d, reason))
            continue
        local = replace(d, contacts=route_contacts(d, meeting.organization))
        events = [e for e in active if _applies(e, d, ae, {org})]
        # A later correction can preclude a retrospective answer. It cannot
        # introduce a new question, new owner or new route into the old plan.
        now = [e for e in current if _applies(e, d, ae, {org})]
        if now:
            guard = _choose(local, ae, now, (meeting.organization,))
            if guard.kind in _HOLDS:
                held.append(Hold(d, _HOLDS[guard.kind]))
                continue
        play = _choose(local, ae, events, (meeting.organization,))
        if play.kind != "Meeting introduction":
            held.append(
                Hold(d, _HOLDS.get(play.kind, "Review the current play first."))
            )
            continue
        owner = next((e.ae for e in reversed(events) if e.kind == "assign"), "")
        topics.append(
            Topic(
                d,
                play.ask,
                _why(local, meeting, owner),
                owner,
                next(iter(local.contacts), None),
            )
        )

    def rank(topic: Topic):
        d = topic.decision
        return (
            d.deadline is None,
            d.deadline or d.window_end or date.max,
            not route_contacts(d, meeting.organization),
            not topic.owner,
        )

    return Brief(meeting, tuple(sorted(topics, key=rank)), tuple(held))
