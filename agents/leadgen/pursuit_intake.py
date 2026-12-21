"""Translate reviewed excerpts into a private, previewable feedback transaction."""

from __future__ import annotations

import hashlib
from datetime import date
from typing import Literal

from pydantic import Field

from ._base import _FrozenContract
from .pursuit_extract import extract
from .pursuit_inputs import Decision
from .pursuit_memory import (
    ACCESS,
    ORGANIZATION,
    TEAM,
    Conflict,
    Memory,
    Observation,
    ReviewMark,
    digest,
    key,
    routes_for,
)

ALLOWED = {
    "known",
    "registered",
    "installed",
    "partner_needed",
    "meeting",
    "relationship",
    "route_blocked",
    "stopped",
    "excluded",
}
MAX_ITEMS = 32


class Item(_FrozenContract):
    kind: str
    quote: str = Field(min_length=1, max_length=800)
    line: int = Field(ge=1)
    speaker: str = Field(default="", max_length=160)
    organization: str = Field(default="", max_length=160)
    expires_on: date | None = None


class Intake(_FrozenContract):
    medium: Literal["email", "transcript"]
    label: str = Field(min_length=1, max_length=150)
    observed_on: date
    source_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    items: tuple[Item, ...] = Field(max_length=MAX_ITEMS)


class Choice(_FrozenContract):
    verdict: Literal["skip", "approve", "reject"] = "skip"
    organization: str = Field(default="", max_length=160)
    expires_on: date | None = None


def scan(
    text: str,
    *,
    medium: str,
    label: str,
    observed_on: date,
    today: date,
    ae: str,
    agency: str,
    routes: tuple[str, ...],
) -> Intake:
    """Keep matching excerpts only. The full normalized input stays in this request."""
    if not text.strip() or len(text) > 100_000 or "\0" in text:
        raise ValueError("Provide up to 100,000 characters of text.")
    if medium not in {"email", "transcript"} or observed_on > today or not ae.strip():
        raise ValueError("Check the source type, date and selected seller.")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.splitlines()
    found = {}
    for c in extract(
        text,
        medium=medium,
        routes=routes,
        ae=ae,
        agency=agency,
        observed_on=observed_on,
    ):
        if (
            c.kind not in ALLOWED
            or not 1 <= c.line <= len(lines)
            or not c.quote.strip()
            or c.quote.strip() not in lines[c.line - 1]
        ):
            raise ValueError("Could not locate an exact source passage.")
        item = Item(
            kind=c.kind,
            quote=c.quote,
            line=c.line,
            speaker=c.speaker,
            organization=c.organization,
            expires_on=c.expires_on,
        )
        found.setdefault((item.kind, key(item.quote), key(item.speaker)), item)
        if len(found) > MAX_ITEMS:
            raise ValueError(
                "More than 32 suggestions. Review a shorter passage about this pursuit."
            )
    return Intake(
        medium=medium,
        label=label.strip()
        or ("Seller email" if medium == "email" else "Meeting transcript"),
        source_hash=hashlib.sha256(text.encode()).hexdigest(),
        observed_on=observed_on,
        items=tuple(found.values()),
    )


def fingerprint(
    packet: Intake, item: Item, decision: Decision, ae: str, book: Memory
) -> str:
    # Use the same boundaries as play resolution. An explicit meeting shared
    # across decisions must remain a single fact when imported and withdrawn.
    scope = ("decision", decision.id)
    if item.kind in ACCESS and item.organization:
        scope = ("organization", key(item.organization))
    elif item.kind == "excluded":
        scope = ("agency", key(decision.agency))
    return digest(
        [
            "intake.v1",
            book.client,
            book.scope,
            scope,
            "" if item.kind in TEAM else key(ae),
            packet.observed_on.isoformat(),
            item.kind,
            key(item.speaker),
            key(item.quote),
        ]
    )


def _approved(
    packet: Intake, item: Item, choice: Choice, routes: tuple[str, ...], today: date
) -> Observation:
    org = ""
    if item.kind in ORGANIZATION:
        org = item.organization or choice.organization
        if (
            not org
            or org not in routes
            or (choice.organization and choice.organization != org)
        ):
            raise ValueError(
                "Choose a matching organization from this pursuit or skip the suggestion."
            )
    elif choice.organization:
        raise ValueError("This fact has no organization field.")
    end = item.expires_on or choice.expires_on
    if item.kind in ACCESS:
        if not end or end < today or (choice.expires_on and choice.expires_on != end):
            raise ValueError(
                "A current, confirmed date is required for access. Skip expired access."
            )
    elif end:
        raise ValueError("This fact has no access date.")
    origin = "Email" if packet.medium == "email" else "Transcript"
    by = f" · {item.speaker[:80]}" if item.speaker else ""
    return Observation(
        kind=item.kind,
        source=f"{origin} · {packet.label}{by} · line {item.line} · {packet.source_hash[:12]}",
        observed_on=packet.observed_on,
        note=item.quote,
        organization=org,
        expires_on=end,
    )


def stage(
    packet: Intake,
    choices: tuple[Choice, ...],
    *,
    book: Memory,
    decision: Decision,
    ae: str,
    run_id: str,
    today: date,
) -> Memory:
    """No IO. Preview and save re-evaluate the same evidence and choices."""
    if (
        len(choices) != len(packet.items)
        or not ae.strip()
        or packet.observed_on > today
    ):
        raise Conflict("Reopen the source and check the seller and observation date.")
    routes = routes_for(decision, book.current(today), ae)
    seen = {m.fingerprint for m in book.reviews}
    new = book
    marks = []
    for item, choice in zip(packet.items, choices, strict=True):
        if choice.verdict == "skip":
            continue
        token = fingerprint(packet, item, decision, ae, book)
        if token in seen or item.kind not in ALLOWED:
            raise Conflict(
                "This suggestion has already been reviewed or is unavailable."
            )
        seen.add(token)
        event_id = None
        if choice.verdict == "approve":
            fact = _approved(packet, item, choice, routes, today)
            change = new.record(
                fact,
                ae=ae,
                agency=decision.agency,
                decision_id=decision.id,
                run_id=run_id,
                today=today,
            )
            if change is new:
                raise Conflict(
                    "A matching observation is already active. Skip it and preview again."
                )
            new = change
            event_id = new.events[-1].id
        marks.append(
            ReviewMark(
                fingerprint=token,
                source_hash=packet.source_hash,
                reviewed_on=today,
                event_id=event_id,
            )
        )
    if not marks:
        raise ValueError(
            "Approve or reject at least one suggestion to preview changes."
        )
    return Memory(
        version="pursuit-memory.v2"
        if book.version == "pursuit-memory.v1"
        else book.version,
        client=new.client,
        scope=new.scope,
        events=new.events,
        reviews=(*book.reviews, *marks),
    )
