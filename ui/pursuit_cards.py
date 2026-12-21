"""Local, read-only card preparation. No Apollo transport or permission writes."""

from __future__ import annotations

import hmac
import json
import re
from collections import defaultdict
from dataclasses import dataclass, replace
from pathlib import Path

from agents import review
from agents.golden_press import phone_policy
from agents.leadgen.pursuit_contacts import REQUIRED as MIN_CONTACTS
from agents.leadgen.pursuit_meetings import hold_reason
from agents.leadgen.pursuit_memory import key
from tools import apollo_credits

_ELIGIBLE = frozenset(
    {
        "Route qualification",
        "Meeting introduction",
        "Warm introduction",
        "Contact needed",
        "Delivery partner",
        "Expansion check",
    }
)


@dataclass(frozen=True)
class Card:
    decision: object
    play: dict
    reason: str
    contacts: tuple = ()
    queued: tuple = ()

    @property
    def ready(self):
        return not self.reason and len(self.contacts) >= MIN_CONTACTS

    @property
    def shortfall(self):
        return max(0, MIN_CONTACTS - len(self.contacts))


@dataclass(frozen=True)
class Batch:
    cards: dict
    people: tuple = ()
    projected: int = 0
    limit: int | None = None
    request: str = ""
    blocked: str = ""

    @property
    def ready(self):
        return sum(card.ready for card in self.cards.values())


def _hold(d, play, owner, ae, today):
    if not owner:
        return "Assign an AE before preparing this card."
    if key(ae) != key(owner):
        return "This pursuit belongs to another AE."
    if d.blocked or play["kind"] not in _ELIGIBLE:
        return "Resolve the current play before requesting contacts."
    if not d.routes:
        return "Establish a buying route in the assessment."
    if reason := hold_reason(d, d.routes[0], today):
        return reason
    if not play["ask"] or not play["action"]:
        return "Add a specific next action and question."
    return ""


def _identity(person):
    return key(person.name), key(person.organization), key(person.role)


def _request(people, projected):
    # Never place free text, seller notes, contact values or titles on the clipboard.
    ids = [
        {"id": p.provider_id, "work_email": p.needs_email, "phone": p.needs_phone}
        for p in people
    ]
    return (
        "Quote one Apollo enrichment request for these exact IDs and missing fields. "
        "Use standard lookups only. No substitutions or personal emails. "
        "Show the total and obtain approval before spending. "
        f"Stop if the quote exceeds {projected} credits. "
        "Confirm phone results can be retrieved before requesting them. "
        "Do not save contacts or start outreach.\n"
        + json.dumps(ids, separators=(",", ":"))
    )


def _ready_play(d, play, contacts):
    """Make a remaining supplier gap explicit without claiming a warm path."""
    if play["kind"] != "Contact needed" or len(d.routes) != 1:
        return play
    org = d.routes[0]
    if play["action"] != f"Identify a verified contact at {org} for {d.title}.":
        return play  # A seller-suggested route must retain its own next move.
    lead = next((p for p in contacts if key(p.organization) != key(org)), None)
    if lead is None:
        return play
    return {
        **play,
        "kind": "Buyer contact",
        "action": (
            f"Start with {lead.name}, {lead.role} at {lead.organization}. "
            f"Use the answer to decide whether to seek an introduction at {org}."
        ),
    }


def _batch(items, coverage, roles, blocked_routes):
    """Exclude conflicts across cards. An existing result never funds another lookup."""
    from tools.target_approval_check import role_key

    identities = defaultdict(set)
    providers = defaultdict(set)
    known = set()
    for result in coverage.values():
        for p in result.contacts + result.candidates:
            identities[p.provider_id].add(_identity(p))
            providers[_identity(p)[:2]].add(p.provider_id)
        known.update(p.provider_id for p in result.contacts)

    def clean(p, decision):
        return (
            len(identities[p.provider_id]) == 1
            and len(providers[_identity(p)[:2]]) == 1
            and key(p.organization) not in blocked_routes.get(decision, ())
        )

    cards = {}
    planned = {}
    for d, play, stop in items:
        if stop:
            cards[d.id] = Card(d, play, stop)
            continue
        result = coverage[d.id]
        contacts = tuple(p for p in result.contacts if clean(p, d.id))
        if result.ready and len(contacts) >= MIN_CONTACTS:
            cards[d.id] = Card(d, _ready_play(d, play, contacts), "", contacts)
            continue
        gap = max(0, MIN_CONTACTS - len(contacts))
        queued = []
        eligible = [
            p
            for p in result.candidates
            if clean(p, d.id)
            and p.provider_id not in known
            and re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", p.provider_id)
            and (p.needs_email or p.needs_phone)
            and any(role_key(i, p.organization, p.role) in roles for i in p.join_ids)
        ]
        # Reuse previously selected people first, then prefer the cheaper missing field.
        for p in sorted(
            eligible,
            key=lambda item: (
                item.provider_id not in planned,
                item.needs_phone,
                item.provider_id,
            ),
        ):
            if len(queued) >= gap:
                break
            if p.provider_id in queued:
                continue
            other = planned.get(p.provider_id)
            if other:
                p = replace(
                    p,
                    needs_email=p.needs_email or other.needs_email,
                    needs_phone=p.needs_phone or other.needs_phone,
                )
            planned[p.provider_id] = p
            queued.append(p.provider_id)
        if queued:
            reason = "Verify the missing fields, then refresh the assessment."
            if len(queued) < gap:
                reason += f" Find {gap - len(queued)} more relevant contacts."
        elif len(contacts) < len(result.contacts):
            reason = "Recheck conflicting identities and unavailable routes before filling the remaining places."
        elif result.candidates and not eligible:
            reason = "Review the people, approved job titles and source links before a lookup."
        else:
            reason = f"Find {gap} more people tied to the requirement or an approved partner."
        cards[d.id] = Card(d, play, reason, contacts, tuple(queued))
    people = tuple(planned.values())
    if not people:
        return Batch(cards)
    rates = apollo_credits.CREDIT_CLASSES
    projected = sum(
        rates["match"]["per_record"]
        + int(p.needs_phone) * rates["direct_dial"]["per_record"]
        for p in people
    )
    try:
        limit = apollo_credits.credit_cap()
    except apollo_credits.CreditRefusal:
        return Batch(
            cards, people, projected, blocked="Check the configured credit cap."
        )
    if projected > limit:
        return Batch(
            cards,
            people,
            projected,
            limit,
            blocked="The full estimate exceeds the configured limit.",
        )
    return Batch(cards, people, projected, limit, _request(people, projected))


def unlocked(server, client):
    return (
        phone_policy.include_mobile()
        and review.target_gate_status(client, review_dir=server.REVIEW_DIR)[0]
    )


def prepare(server, run, decisions, context, book, ae, today):
    """Recalculate from current server data. No client-supplied lists or counts."""
    from agents.leadgen.pursuit_contacts import coverage_many
    from tools.target_approval_check import approved_roles

    active = sorted(book.current(today), key=lambda e: e.observed_on)
    owners = {e.decision_id: e.ae for e in active if e.kind == "assign"}
    blocked = defaultdict(set)
    for e in active:
        if e.kind == "route_blocked" and key(e.ae) == key(ae):
            blocked[e.decision_id].add(key(e.organization))
    plays = {p["id"]: p for p in context["rows"]}
    items = []
    for d in decisions:
        play = plays[d.id]
        stop = _hold(d, play, owners.get(d.id), ae, today)
        if not stop and all(key(org) in blocked[d.id] for org in d.routes):
            stop = "Identify an available route before requesting contacts."
        items.append((d, play, stop))

    def locked(reason):
        return Batch(
            {d.id: Card(d, play, stop or reason) for d, play, stop in items},
            blocked=reason,
        )

    ids = [d.id for d, _, stop in items if not stop]
    if not ids:
        return Batch({d.id: Card(d, play, stop) for d, play, stop in items})
    if not phone_policy.include_mobile():
        return locked("Mobile details are hidden by the operator.")
    if not unlocked(server, run.client_name):
        return locked(
            "Open Review and confirm the current assessment and Target approval."
        )
    results = coverage_many(run, today=today, decision_ids=ids)
    roles = frozenset()
    if any(result.candidates for result in results.values()):
        roles = approved_roles(
            run.client_name, root=Path(server.ROOT), review_dir=server.REVIEW_DIR
        )
    batch = _batch(items, results, roles, blocked)
    if not unlocked(server, run.client_name):
        return locked("Target permissions changed. Reopen AE plays.")
    return batch


def _digest(token, batch, run, book, ae, today, selected):
    from dataclasses import asdict

    content = [asdict(p) for p in batch.people]
    card = batch.cards[selected]
    return token(
        "card",
        run.client_name,
        run.run_id,
        ae,
        book.revision,
        today.isoformat(),
        selected,
        card.play,
        batch.request,
        content,
        [asdict(p) for p in card.contacts],
    )


def card_view(
    server, run, inputs, context, book, store, ae, today, choice, token, current
):
    from flask import jsonify, make_response, render_template_string, request

    from agents.leadgen.pursuit_memory import Conflict

    mode = request.args.get("view", "")
    batch = prepare(server, run, inputs, context, book, ae, today)
    item = batch.cards[choice.id]
    if (
        current(server, run.client_name).run_id != run.run_id
        or store.read().revision != book.revision
        or today != server._utc_today()
    ):
        raise Conflict("The assessment or feedback changed. Reopen AE plays.")
    binding = _digest(token, batch, run, book, ae, today, choice.id)
    if not mode:
        return {"cards": batch, "card": item, "card_binding": binding}
    if (
        request.args.get("run_id") != run.run_id
        or request.args.get("decision_id") != choice.id
        or any(len(request.args.getlist(k)) != 1 for k in request.args)
        or not hmac.compare_digest(
            request.args.get("binding", "").encode(), binding.encode()
        )
        or not unlocked(server, run.client_name)
    ):
        raise Conflict("Card details changed. Reopen AE plays.")
    if mode == "estimate" and batch.request:
        response = jsonify({"request": batch.request})
    elif mode == "card" and item.ready:
        template = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
        response = make_response(
            render_template_string(
                template,
                ae=ae,
                client=run.client_name,
                day=today,
                card=item,
                decision=item.decision,
                play=item.play,
            )
        )
    else:
        raise Conflict("Complete the required contact checks before opening this view.")
    response.headers.update(
        {
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "X-Frame-Options": "DENY",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        }
    )
    return response
