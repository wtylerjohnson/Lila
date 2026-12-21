"""Resolve private sales observations against current, source-bound decisions.

No changes to Assess, Press, activation, or permissions. These are internal
review suggestions. Only organizations with exact matching names are joined.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import date

from .pursuit_inputs import Decision
from .pursuit_memory import (
    ACCESS,
    KINDS,
    OUTCOMES,
    TEAM,
    Event,
    Memory,
    key,
    routes_for,
)


@dataclass(frozen=True)
class Play:
    kind: str
    action: str
    ask: str
    reason: str
    source: str = ""


def _applies(event: Event, decision: Decision, ae: str, routes: set[str]) -> bool:
    if event.kind == "excluded":
        return key(event.ae) == key(ae) and key(event.agency) == key(decision.agency)
    if event.kind in ACCESS:
        return key(event.ae) == key(ae) and (
            event.decision_id == decision.id or key(event.organization) in routes
        )
    return event.decision_id == decision.id and (
        event.kind in TEAM or key(event.ae) == key(ae)
    )


def _route_question(d: Decision, organization: str, default: str) -> str:
    """Use an existing question only on its original decision and route."""
    for person in d.contacts:
        if key(person.organization) == key(organization) and person.ask:
            return person.ask
    # Do not carry a supplier's question over to a proposed replacement.
    ask = d.ask.strip()
    if (
        len(d.routes) == 1
        and key(d.routes[0]) == key(organization)
        and ask.endswith("?")
        and ask.count("?") == 1
        and re.search(r"(?<!\w)" + re.escape(key(organization)) + r"(?!\w)", key(ask))
    ):
        return ask
    return default


def _choose(d: Decision, ae: str, events: list[Event], routes: tuple[str, ...]) -> Play:
    # Ordered by effective date, then append order. Corrections use withdrawal.
    latest = {e.kind: e for e in events}
    if d.blocked:
        return Play(
            "On hold", "Review the assessment before choosing a route.", "", d.blocked
        )
    if not ae:
        return Play(
            "Select AE",
            "Enter the account executive responsible for this review.",
            "",
            "Access and territory depend on the seller.",
        )
    for kind, label, action in (
        ("stopped", "Stopped", "Keep this pursuit closed until the decision changes."),
        ("excluded", "Reassign", f"Identify the AE responsible for {d.agency}."),
        (
            "registered",
            "Partner protected",
            f"Keep the registered partner on {d.title}. Check with the account owner before proposing another introduction.",
        ),
    ):
        if kind in latest:
            e = latest[kind]
            ask = (
                "Which requirement, if any, remains outside the current response?"
                if kind == "registered"
                else ""
            )
            return Play(label, action, ask, e.note, e.source)
    blocked = {key(e.organization): e for e in events if e.kind == "route_blocked"}
    available = [org for org in routes if key(org) not in blocked]
    matched = [
        e
        for e in events
        if e.kind in ACCESS
        and key(e.organization) in {key(org) for org in available}
        and (
            e.kind != "meeting"
            or (
                (not d.deadline or e.expires_on < d.deadline)
                and (not d.window_end or e.expires_on <= d.window_end)
            )
        )
    ]
    valid_access = {e.id for e in matched}
    # A milestone changes the next step only until a newer decision or route
    # update arrives. Keep the milestone in history and measurement.
    progress = next(
        (
            e.kind
            for e in reversed(events)
            if e.kind not in {"assign", "accepted", "known"}
            and (e.kind not in ACCESS or e.id in valid_access)
        ),
        "",
    )
    if progress == "advanced":
        e = latest["advanced"]
        return Play(
            "Advanced",
            "Confirm the next buying milestone and its owner.",
            "Which decision is due next, and when?",
            e.note,
            e.source,
        )
    if progress == "conversation":
        e = latest["conversation"]
        return Play(
            "Follow up",
            "Review the decision-maker’s answer before proposing another introduction.",
            "What did the buyer agree to do next?",
            e.note,
            e.source,
        )
    if progress == "executed":
        e = latest["executed"]
        return Play(
            "Awaiting outcome",
            "Record the result before repeating this action.",
            "Did the action establish a new route or close one?",
            e.note,
            e.source,
        )

    known = d.known or "known" in latest
    if "installed" in latest:
        focus = f"Which part of {d.title} falls outside the existing installation or entitlement?"
    elif "partner_needed" in latest:
        focus = f"Would your team bid and staff the services required for {d.title}?"
    elif known:
        focus = f"Which decision on {d.title} still needs an introduction?"
    else:
        focus = f"Who owns the technical decision for {d.title}?"
    if matched:
        meetings = [e for e in reversed(matched) if e.kind == "meeting"]
        e = min(meetings, key=lambda m: m.expires_on) if meetings else matched[-1]
        # Reuse a reviewed question only for the same organization and
        # decision. A seller correction takes precedence over the old ask.
        if not (known or "installed" in latest or "partner_needed" in latest):
            focus = _route_question(d, e.organization, focus)
        if meetings:
            when = f"{e.expires_on:%B} {e.expires_on.day}, {e.expires_on.year}"
            action = (
                f"Use the {e.organization} session on {when} to get an introduction "
                f"to the person responsible for {d.title}."
            )
            return Play("Meeting introduction", action, focus, e.note, e.source)
        return Play(
            "Warm introduction",
            f"Use the existing relationship at {e.organization} to identify the owner of {d.title}.",
            focus,
            e.note,
            e.source,
        )
    if blocked and not available:
        e = latest["route_blocked"]
        return Play(
            "Find another route",
            f"Identify a different organization for {d.title}.",
            "Who else can influence this decision?",
            e.note,
            e.source,
        )
    if "partner_needed" in latest:
        e = latest["partner_needed"]
        return Play(
            "Delivery partner",
            f"Check delivery capacity and willingness to bid for {d.title}.",
            focus,
            e.note,
            e.source,
        )
    if "installed" in latest:
        e = latest["installed"]
        return Play(
            "Expansion check",
            f"Compare {d.title} with the current scope before proposing a purchase.",
            focus,
            e.note,
            e.source,
        )
    if known:
        e = latest.get("known")
        return Play(
            "Existing pursuit",
            f"Review {d.title} with the current account owner before proposing a new introduction.",
            focus,
            e.note if e else "Already identified in the assessment.",
            e.source if e else "",
        )
    if available:
        for org in available:
            person = next(
                (p for p in d.contacts if key(p.organization) == key(org)), None
            )
            if person:
                return Play(
                    "Route qualification",
                    f"Review {person.name} at {org} as the entry point for {d.title}.",
                    person.ask or focus,
                    "The current assessment identifies a contact at this organization.",
                    person.source_url,
                )
        org = available[0]
        e = next(
            (
                v
                for v in reversed(events)
                if v.kind == "route" and key(v.organization) == key(org)
            ),
            None,
        )
        return Play(
            "Contact needed",
            f"Identify a verified contact at {org} for {d.title}.",
            _route_question(d, org, focus),
            "The proposed organization has no matching verified contact in the current assessment.",
            e.source if e else "",
        )
    return Play(
        "Research",
        f"Establish a purchasing route for {d.title}.",
        d.ask or focus,
        "The assessment has no named supplier route.",
    )


def review(
    decisions: tuple[Decision, ...],
    book: Memory,
    *,
    ae: str,
    today: date,
    decision_id: str = "",
) -> dict:
    """Read-only projection. AE milestones count distinct decisions in this review."""
    if len({d.id for d in decisions}) != len(decisions):
        raise ValueError("Ambiguous decision identity.")
    if decision_id and not any(d.id == decision_id for d in decisions):
        raise ValueError("This decision is no longer in the current assessment.")
    active = sorted(book.current(today), key=lambda e: e.observed_on)
    owners = {e.decision_id: e.ae for e in active if e.kind == "assign"}
    ids = {d.id for d in decisions}
    metrics = {
        KINDS[k]: len(
            {
                e.decision_id
                for e in active
                if e.kind == k and e.decision_id in ids and key(e.ae) == key(ae)
            }
        )
        for k in OUTCOMES
    }
    rows, selected = [], None
    current_ids = {e.id for e in active}
    for d in decisions:
        routes = routes_for(d, active, ae)
        organizations = {key(r) for r in routes}
        events = [e for e in active if _applies(e, d, ae, organizations)]
        play = _choose(d, ae, events, routes)
        row = {
            "id": d.id,
            "title": d.title,
            "agency": d.agency,
            "status": d.status,
            "kind": play.kind,
            "action": play.action,
            "ask": play.ask,
        }
        rows.append(row)
        if (not decision_id and selected is None) or decision_id == d.id:
            history = [
                dict(
                    e.model_dump(mode="json"),
                    kind=KINDS[e.kind],
                    active=e.id in current_ids,
                    withdrawable=e.id in current_ids and key(e.ae) == key(ae),
                )
                for e in reversed(book.events)
                if e.kind != "withdraw" and _applies(e, d, ae, organizations)
            ]
            selected = dict(
                row,
                **asdict(play),
                owner=owners.get(d.id, ""),
                requirement=d.requirement,
                routes=routes,
                deadline=d.deadline.isoformat() if d.deadline else None,
                evidence=d.evidence,
                history=history,
            )
    return {
        "rows": rows,
        "selected": selected,
        "metrics": metrics,
        "revision": book.revision,
    }
