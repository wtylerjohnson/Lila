"""Private operator observations, separate from Assess evidence and permissions."""

from __future__ import annotations

import fcntl
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from agents.assess.contracts import AssessRun
from agents.assess.ledger import assess_client_storage_key
from agents.assess.research_subjects import digest
from tools.artifacts import atomic_write_json

from ._base import _FrozenContract

KINDS = {
    "assign": "Assigned owner",
    "meeting": "Upcoming meeting or training",
    "relationship": "Existing relationship",
    "route": "Proposed organization",
    "route_blocked": "Route already tried",
    "excluded": "Outside AE territory",
    "registered": "Partner already registered",
    "known": "Already pursuing",
    "partner_needed": "Delivery partner needed",
    "installed": "Product already installed",
    "accepted": "Play accepted",
    "executed": "Action taken",
    "conversation": "Decision-maker conversation",
    "advanced": "Buying decision advanced",
    "stopped": "Pursuit stopped",
}
ACCESS = {"meeting", "relationship"}
ORGANIZATION = ACCESS | {"route", "route_blocked"}
TEAM = {"assign", "registered", "known", "stopped", "installed", "partner_needed"}
OUTCOMES = ("accepted", "executed", "conversation", "advanced", "stopped")


def key(text: str) -> str:
    """No fuzzy matches, parent-company expansions or guessed aliases."""
    return " ".join(text.split()).casefold()


class Observation(_FrozenContract):
    kind: str
    observed_on: date
    source: str = Field(min_length=1, max_length=300)
    note: str = Field(min_length=1, max_length=800)
    organization: str = Field(default="", max_length=160)
    expires_on: date | None = None
    target_id: str = ""

    @model_validator(mode="after")
    def _fields(self):
        if self.kind not in KINDS and self.kind != "withdraw":
            raise ValueError("Choose a feedback type.")
        if (self.kind == "withdraw") != bool(self.target_id):
            raise ValueError("Select one observation to withdraw.")
        if (self.kind in ORGANIZATION) != bool(self.organization):
            raise ValueError("Specify an organization only for access or routing.")
        if (self.kind in ACCESS) != bool(self.expires_on):
            raise ValueError(
                "Specify a meeting or review date for time-limited access."
            )
        if self.expires_on and self.expires_on < self.observed_on:
            raise ValueError("Access cannot end before the observation.")
        return self


class MeetingAnswer(_FrozenContract):
    """Keep the exact question and meeting identity with its private answer."""

    meeting_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    origin: str = Field(pattern=r"^[a-f0-9]{64}$")
    question: str = Field(min_length=1, max_length=2000)
    follow_up: str = Field(default="", max_length=300)
    due_on: date | None = None

    @model_validator(mode="after")
    def _pair(self):
        if bool(self.follow_up) != bool(self.due_on):
            raise ValueError("Provide both a follow-up and its due date.")
        return self


class Event(Observation):
    ae: str = Field(min_length=1, max_length=120)
    agency: str = Field(min_length=1)
    decision_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    run_id: str = Field(min_length=1)
    id: str = Field(pattern=r"^[a-f0-9]{64}$")
    meeting: MeetingAnswer | None = None
    done_for: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")

    @property
    def meeting_id(self):
        return self.meeting.meeting_id if self.meeting else None

    def identity_data(self) -> dict:
        # Optional extensions must not alter the payload of a historical event.
        omit = {"id"}
        if self.meeting is None:
            omit.add("meeting")
        if self.done_for is None:
            omit.add("done_for")
        return self.model_dump(mode="json", exclude=omit)


class ReviewMark(_FrozenContract):
    """No text for rejected suggestions. Accepted quotes live on the event."""

    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    source_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    reviewed_on: date
    event_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class Memory(_FrozenContract):
    version: Literal["pursuit-memory.v1", "pursuit-memory.v2", "pursuit-memory.v3"] = (
        "pursuit-memory.v1"
    )
    client: str
    scope: str
    events: tuple[Event, ...] = ()
    reviews: tuple[ReviewMark, ...] = ()

    @model_validator(mode="after")
    def _history(self):
        active = {}
        for i, event in enumerate(self.events):
            if event.id != digest(
                [
                    self.client,
                    self.scope,
                    i,
                    event.identity_data(),
                ]
            ):
                raise ValueError(
                    "Pursuit history does not match this customer or entry."
                )
            if event.meeting or event.done_for:
                self._validate_result(event, active)
            if event.kind == "withdraw":
                original = active.pop(event.target_id, None)
                if (
                    not original
                    or any(e.done_for == event.target_id for e in active.values())
                    or key(original.ae) != key(event.ae)
                    or original.decision_id != event.decision_id
                    or original.agency != event.agency
                    or event.observed_on < original.observed_on
                ):
                    raise ValueError("Withdrawal does not match an active observation.")
            else:
                active[event.id] = event
        if self.reviews:
            if self.version == "pursuit-memory.v1":
                raise ValueError("Source reviews require version 2.")
            by_id = {e.id: e for e in self.events if e.kind != "withdraw"}
            seen = set()
            for mark in self.reviews:
                if mark.fingerprint in seen:
                    raise ValueError("Duplicate source review.")
                seen.add(mark.fingerprint)
                if mark.event_id:
                    e = by_id.get(mark.event_id)
                    if not e or e.observed_on > mark.reviewed_on:
                        raise ValueError("Source review does not match a saved event.")
        return self

    def _validate_result(self, event: Event, active: dict) -> None:
        if self.version != "pursuit-memory.v3" or (event.meeting and event.done_for):
            raise ValueError("Invalid meeting record.")
        if event.meeting:
            from .pursuit_meetings import meeting_key

            answer = event.meeting
            origin = active.get(answer.origin)
            if (
                not origin
                or origin.kind != "meeting"
                or key(origin.ae) != key(event.ae)
                or event.observed_on != origin.expires_on
                or answer.meeting_id
                != meeting_key(self, event.ae, origin.organization, origin.expires_on)
                or event.kind
                not in {
                    "executed",
                    "conversation",
                    "advanced",
                    "registered",
                    "route_blocked",
                }
                or (
                    event.kind == "route_blocked"
                    and key(origin.organization) != key(event.organization)
                )
                or (
                    answer.due_on
                    and (
                        answer.due_on < event.observed_on
                        or event.kind in {"registered", "route_blocked"}
                    )
                )
                or any(
                    e.meeting_id == answer.meeting_id
                    and e.decision_id == event.decision_id
                    for e in active.values()
                )
            ):
                raise ValueError(
                    "The answer does not belong to an open meeting question."
                )
        else:
            task = active.get(event.done_for)
            if (
                not task
                or not task.meeting
                or not task.meeting.follow_up
                or event.kind != "executed"
                or key(task.ae) != key(event.ae)
                or task.decision_id != event.decision_id
                or task.agency != event.agency
                or event.observed_on < task.observed_on
                or any(e.done_for == event.done_for for e in active.values())
            ):
                raise ValueError("The follow-up is unavailable.")

    @property
    def revision(self) -> str:
        return digest(self.model_dump(mode="json"))

    def current(self, today: date) -> tuple[Event, ...]:
        """Replay with an inclusive last day and explicit, dated withdrawals."""
        withdrawn = {
            e.target_id
            for e in self.events
            if e.kind == "withdraw" and e.observed_on <= today
        }
        return tuple(
            e
            for e in self.events
            if e.kind != "withdraw"
            and e.id not in withdrawn
            and e.observed_on <= today
            and (not e.expires_on or today <= e.expires_on)
        )

    def record(
        self,
        observation: Observation,
        *,
        ae: str,
        decision_id: str,
        agency: str,
        run_id: str,
        today: date,
        meeting: MeetingAnswer | None = None,
        done_for: str | None = None,
    ) -> Memory:
        if observation.observed_on > today:
            raise ValueError("The observation cannot be future-dated.")
        if observation.expires_on and observation.expires_on < today:
            raise ValueError("The meeting or review date has passed.")
        attrs = dict(
            observation.model_dump(mode="json"),
            ae=ae.strip(),
            agency=agency.strip(),
            run_id=run_id.strip(),
            decision_id=decision_id,
        )
        if meeting:
            attrs["meeting"] = meeting.model_dump(mode="json")
        if done_for:
            attrs["done_for"] = done_for
        if observation.kind == "withdraw":
            if any(e.done_for == observation.target_id for e in self.current(today)):
                raise ValueError(
                    "Withdraw the completion before correcting this answer."
                )
            if not any(e.id == observation.target_id for e in self.current(today)):
                raise ValueError("The observation is no longer active.")
        else:
            for e in self.current(today):
                if (
                    e.decision_id == decision_id
                    and e.meeting == meeting
                    and e.done_for == done_for
                    and key(e.ae) == key(ae)
                    and observation.model_dump()
                    == e.model_dump(include=set(Observation.model_fields))
                ):
                    return self
        event = Event(
            **attrs, id=digest([self.client, self.scope, len(self.events), attrs])
        )
        return Memory(
            version="pursuit-memory.v3" if meeting or done_for else self.version,
            client=self.client,
            scope=self.scope,
            events=(*self.events, event),
            reviews=self.reviews,
        )


def routes_for(decision, active, ae: str) -> tuple[str, ...]:
    proposed = [
        e.organization
        for e in reversed(active)
        if e.kind == "route" and e.decision_id == decision.id and key(e.ae) == key(ae)
    ]
    unique = {}
    for name in (*proposed, *decision.routes):
        unique.setdefault(key(name), name)
    return tuple(unique.values())


class Conflict(ValueError):
    """Another tab or operator has updated the customer record."""


class Store:
    """One versioned, private review history per exact client and collection scope."""

    def __init__(self, review_dir: str | Path, run: AssessRun):
        scope = run.scope.model_dump(mode="json")
        scope["agencies"].sort(key=lambda a: (a["name"], a["abbr"] or ""))
        self.empty = Memory(client=run.client_name, scope=digest(scope))
        self.run_id = run.run_id
        self.path = (
            Path(review_dir)
            / "pursuits"
            / assess_client_storage_key(run.client_name)
            / (self.empty.scope + ".json")
        )

    def read(self) -> Memory:
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return self.empty
        book = Memory.model_validate_json(raw)
        if book.client != self.empty.client or book.scope != self.empty.scope:
            raise ValueError("The pursuit file belongs to a different client or scope.")
        return book

    @contextmanager
    def _locked(self, revision: str):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            book = self.read()
            if revision != book.revision:
                raise Conflict(
                    "The feedback changed. Reload the latest play before saving."
                )
            yield book

    @staticmethod
    def _save_data(book: Memory) -> dict:
        # Manual feedback on a legacy record keeps its original disk shape.
        data = book.model_dump(
            mode="json",
            exclude={"reviews"} if book.version == "pursuit-memory.v1" else set(),
        )
        if book.version != "pursuit-memory.v3":
            for event in data["events"]:
                event.pop("meeting")
                event.pop("done_for")
        return data

    def commit_review(self, updated: Memory, *, revision: str) -> None:
        """Commit the previewed review as a single append under the writer lock."""
        with self._locked(revision) as book:
            events = updated.events[len(book.events) :]
            marks = updated.reviews[len(book.reviews) :]
            if (
                updated.client != book.client
                or updated.scope != book.scope
                or updated.events[: len(book.events)] != book.events
                or updated.reviews[: len(book.reviews)] != book.reviews
                or not marks
                or any(e.run_id != self.run_id for e in events)
                or [e.id for e in events] != [m.event_id for m in marks if m.event_id]
            ):
                raise Conflict(
                    "This review no longer matches the current pursuit history."
                )
            atomic_write_json(self.path, self._save_data(updated))

    def commit_result(self, updated: Memory, *, revision: str) -> None:
        """Save exactly one reviewed answer or completion using the current revision."""
        with self._locked(revision) as book:
            if (
                updated.client != book.client
                or updated.scope != book.scope
                or updated.events[:-1] != book.events
                or not updated.events
                or updated.reviews != book.reviews
                or updated.events[-1].run_id != self.run_id
                or not (updated.events[-1].meeting or updated.events[-1].done_for)
            ):
                raise Conflict("This answer no longer matches the current review.")
            atomic_write_json(self.path, self._save_data(updated))

    def append(
        self, observation: Observation, *, ae: str, decision, today: date, revision: str
    ) -> Memory:
        with self._locked(revision) as book:
            origin_id, origin_agency = decision.id, decision.agency
            if observation.kind == "withdraw":
                # A scoped exclusion or relationship can still apply after the
                # source decision has disappeared. Validate the displayed edge,
                # then append the correction against its original identity.
                original = next(
                    (
                        e
                        for e in book.current(today)
                        if e.id == observation.target_id and key(e.ae) == key(ae)
                    ),
                    None,
                )
                if not original:
                    raise ValueError("The observation is unavailable.")
                if original.decision_id != decision.id:
                    same_agency = original.kind == "excluded" and key(
                        original.agency
                    ) == key(decision.agency)
                    same_route = original.kind in ACCESS and key(
                        original.organization
                    ) in {
                        key(org)
                        for org in routes_for(decision, book.current(today), ae)
                    }
                    if not (same_agency or same_route):
                        raise ValueError(
                            "The observation belongs to a different pursuit."
                        )
                    origin_id, origin_agency = original.decision_id, original.agency
            new = book.record(
                observation,
                ae=ae,
                decision_id=origin_id,
                agency=origin_agency,
                run_id=self.run_id,
                today=today,
            )
            if new is not book:
                atomic_write_json(self.path, self._save_data(new))
            return new
