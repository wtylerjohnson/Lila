"""Turn a confirmed meeting answer into a private fact and an optional commitment."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .pursuit_inputs import Decision
from .pursuit_meetings import brief, hold_reason, meeting_key
from .pursuit_memory import Conflict, Event, MeetingAnswer, Memory, Observation, key

RESULTS = {
    "executed": "Asked, waiting for an answer",
    "conversation": "Spoke with the decision-maker",
    "advanced": "Buyer agreed to a next step",
    "route_blocked": "This organization cannot help",
    "registered": "Partner registration confirmed for the team",
}


@dataclass(frozen=True)
class FollowUp:
    decision: Decision
    answer: Event
    organization: str
    hold: str


def answers(book: Memory, *, ae: str, today: date, meeting_id: str) -> dict[str, Event]:
    return {
        e.decision_id: e
        for e in book.current(today)
        if e.meeting_id == meeting_id and key(e.ae) == key(ae)
    }


def record_answer(
    decisions: tuple[Decision, ...],
    book: Memory,
    *,
    ae: str,
    today: date,
    meeting_id: str,
    decision_id: str,
    kind: str,
    note: str,
    run_id: str,
    follow_up: str = "",
    due_on: date | None = None,
) -> Memory:
    """Recompute the question, origin, organization and date from the local record."""
    plan = brief(decisions, book, ae=ae, today=today, meeting_id=meeting_id)
    meeting = plan.meeting
    topic = next((t for t in plan.agenda if t.decision.id == decision_id), None)
    if not topic or meeting.day > today:
        raise Conflict("This question is unavailable for debrief.")
    if decision_id in answers(book, ae=ae, today=today, meeting_id=meeting_id):
        raise Conflict("Withdraw the earlier answer before replacing it.")
    if kind not in RESULTS:
        raise ValueError("Choose a meeting outcome.")
    if not note.strip():
        raise ValueError("Record the answer or what happened.")
    if bool(follow_up.strip()) != bool(due_on):
        raise ValueError("Provide both a follow-up and its due date.")
    d = topic.decision
    if due_on:
        if kind in {"registered", "route_blocked"}:
            raise ValueError(
                "Remove the follow-up for a protected partner or closed route."
            )
        if (
            due_on < meeting.day
            or (d.deadline and due_on >= d.deadline)
            or (d.window_end and due_on > d.window_end)
        ):
            raise ValueError(
                "Choose a date from the meeting through the open buying window, before any deadline."
            )
    return book.record(
        Observation(
            kind=kind,
            observed_on=meeting.day,
            organization=meeting.organization if kind == "route_blocked" else "",
            source=f"{meeting.organization} meeting · {meeting.day}",
            note=note,
        ),
        meeting=MeetingAnswer(
            meeting_id=meeting.id,
            origin=meeting.event_ids[0],
            question=topic.ask,
            follow_up=follow_up,
            due_on=due_on,
        ),
        ae=ae,
        decision_id=d.id,
        agency=d.agency,
        run_id=run_id,
        today=today,
    )


def open_followups(
    decisions: tuple[Decision, ...], book: Memory, *, ae: str, today: date
) -> tuple[FollowUp, ...]:
    """Recheck the current scope, ownership, route and clocks, even after 30 days."""
    by_id = {d.id: d for d in decisions}
    if len(by_id) != len(decisions):
        raise ValueError("Ambiguous decision identity.")
    current = sorted(book.current(today), key=lambda e: e.observed_on)
    origins = {e.id: e for e in book.events if e.kind == "meeting"}
    done = {e.done_for for e in current if e.done_for}
    withdrawn = {
        e.target_id
        for e in book.events
        if e.kind == "withdraw" and e.observed_on <= today
    }
    sessions = {
        meeting_key(book, origin.ae, origin.organization, origin.expires_on)
        for origin in origins.values()
        if origin.id not in withdrawn and origin.observed_on <= today
    }
    owners = {e.decision_id: key(e.ae) for e in current if e.kind == "assign"}
    excluded = {
        key(e.agency) for e in current if e.kind == "excluded" and key(e.ae) == key(ae)
    }
    protected = {e.decision_id for e in current if e.kind == "registered"}
    stopped = {e.decision_id for e in current if e.kind == "stopped"}
    blocked = {
        (e.decision_id, key(e.organization))
        for e in current
        if e.kind == "route_blocked" and key(e.ae) == key(ae)
    }
    tasks = []
    for e in current:
        a = e.meeting
        d = by_id.get(e.decision_id)
        if (
            not a
            or not a.follow_up
            or e.id in done
            or not d
            or key(e.ae) != key(ae)
            or owners.get(d.id, key(ae)) != key(ae)
        ):
            continue
        org = origins[a.origin].organization
        reason = hold_reason(d, org, max(today, a.due_on))
        if d.id in stopped:
            reason = "The team stopped this pursuit."
        elif key(d.agency) in excluded:
            reason = "Outside this seller’s territory."
        elif d.id in protected:
            reason = "A partner is already registered."
        elif (d.id, key(org)) in blocked:
            reason = "This route is closed."
        elif a.meeting_id not in sessions:
            reason = "The original meeting was withdrawn."
        tasks.append(FollowUp(d, e, org, reason))
    return tuple(sorted(tasks, key=lambda t: (t.answer.meeting.due_on, t.decision.id)))


def finish_followup(
    decisions: tuple[Decision, ...],
    book: Memory,
    *,
    ae: str,
    today: date,
    decision_id: str,
    done_for: str,
    run_id: str,
) -> Memory:
    task = next(
        (
            t
            for t in open_followups(decisions, book, ae=ae, today=today)
            if t.decision.id == decision_id and t.answer.id == done_for and not t.hold
        ),
        None,
    )
    if not task:
        raise Conflict("This follow-up is unavailable. Review the current play.")
    return book.record(
        Observation(
            kind="executed",
            observed_on=today,
            source=f"{task.organization} meeting follow-up · {task.answer.observed_on}",
            note=f"Completed · {task.answer.meeting.follow_up}",
        ),
        done_for=done_for,
        ae=ae,
        decision_id=decision_id,
        agency=task.decision.agency,
        run_id=run_id,
        today=today,
    )
