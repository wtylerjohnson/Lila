"""AE-INTAKE-065. Synthetic source review, durable history and replay."""

import hashlib
import json
from dataclasses import replace
from datetime import timedelta

import pytest

from agents.leadgen.pursuit_intake import Choice, scan, stage
from agents.leadgen.pursuit_memory import Conflict, Memory, Store
from tests.test_pursuit_plays import (
    BLANK,
    FIRST,
    NEXT,
    ORG,
    REP,
    SECOND,
    TODAY,
    fact,
    play,
)
from tests.test_research_buying_event import evidence_case, make_run

APPROVE = Choice(verdict="approve")
REJECT = Choice(verdict="reject")
SKIP = Choice()
KNOWN = "We are already tracking this."
REGISTERED = "We already have a registered partner."
TRAINING = "Taylor Example: I am meeting East Devices next week."


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path, make_run(*evidence_case()))


def source(text, *, medium="email", observed_on=TODAY):
    return scan(
        text,
        medium=medium,
        label="Seller update",
        today=TODAY,
        ae=REP,
        agency=FIRST.agency,
        routes=FIRST.routes,
        observed_on=observed_on,
    )


def preview(packet, *choices, book=BLANK, ae=REP, decision=FIRST, run_id="initial"):
    return stage(
        packet, choices, book=book, decision=decision, ae=ae, run_id=run_id, today=TODAY
    )


def test_review_changes_only_the_approved_play_and_retains_source_locator(store):
    text = f"Internal subject\r\n{KNOWN}\r\n{REGISTERED}\r\nPrivate signature"
    packet = source(text)
    assert [item.kind for item in packet.items] == ["known", "registered"]
    assert (
        packet.source_hash
        == hashlib.sha256(text.replace("\r\n", "\n").encode()).hexdigest()
    )
    initial = store.read()
    updated = preview(packet, REJECT, APPROVE, book=initial, run_id=store.run_id)
    assert not store.path.exists()
    assert play(initial)["kind"] == "Route qualification"
    assert play(updated)["kind"] == "Partner protected"
    assert play(updated, ae="Other")["kind"] == "Partner protected"
    assert play(updated, SECOND)["kind"] == "Route qualification"
    store.commit_review(updated, revision=initial.revision)
    saved = store.read()
    assert saved == updated
    (event,) = saved.events
    assert event.note == REGISTERED
    assert "line 3" in event.source and packet.source_hash[:12] in event.source
    assert [mark.event_id for mark in saved.reviews] == [None, event.id]
    assert all(mark.source_hash == packet.source_hash for mark in saved.reviews)
    for path in store.path.parent.rglob("*.json"):
        if not path.is_file():
            continue
        raw = path.read_text()
        assert KNOWN not in raw and "Private signature" not in raw
    again = source(f"Another subject\n\n{KNOWN}\n{REGISTERED}")
    with pytest.raises(Conflict):
        preview(again, APPROVE, SKIP, book=saved)
    with pytest.raises(Conflict):
        preview(
            again,
            SKIP,
            APPROVE,
            book=saved,
            ae="Other",
            decision=replace(FIRST, routes=("New route",)),
        )


def test_rejection_is_persistent_without_source_content(store):
    initial = store.read()
    packet = source(REGISTERED)
    updated = preview(packet, REJECT, book=initial, run_id=store.run_id)
    store.commit_review(updated, revision=initial.revision)
    saved = store.read()
    assert not saved.events and not saved.reviews[0].event_id
    assert play(saved) == play(initial)
    assert REGISTERED not in store.path.read_text()
    assert "Seller update" not in store.path.read_text()
    with pytest.raises(Conflict):
        preview(packet, APPROVE, book=saved)
    assert (
        play(preview(packet, APPROVE, book=saved, decision=SECOND), SECOND)["kind"]
        == "Partner protected"
    )


def test_v1_history_survives_review_and_subsequent_manual_withdrawal(store):
    params = {"ae": REP, "decision": FIRST, "today": TODAY}
    old = store.append(fact("assign"), revision=store.read().revision, **params)
    assert "reviews" not in json.loads(store.path.read_bytes())
    packet = source(KNOWN)
    updated = preview(packet, APPROVE, book=old, run_id=store.run_id)
    store.commit_review(updated, revision=old.revision)
    saved = store.read()
    assert saved.version == "pursuit-memory.v2"
    assert saved.events[0] == old.events[0]
    assert play(saved)["kind"] == "Existing pursuit"
    store.append(
        fact("withdraw", target_id=saved.events[-1].id),
        revision=saved.revision,
        **params,
    )
    corrected = store.read()
    assert corrected.reviews == saved.reviews
    assert play(corrected)["kind"] == "Route qualification"
    with pytest.raises(Conflict):
        preview(packet, APPROVE, book=corrected)


def test_dated_meeting_is_scoped_and_replays_only_until_expiry():
    packet = source(TRAINING, medium="transcript")
    (item,) = packet.items
    assert item.organization == ORG and item.expires_on is None
    confirmed = Choice(verdict="approve", expires_on=NEXT)
    changed = preview(packet, confirmed)
    assert REP in changed.events[0].source
    assert play(changed, SECOND)["kind"] == "Meeting introduction"
    assert play(changed, ae="Other")["kind"] == "Route qualification"
    assert (
        play(changed, today=NEXT + timedelta(days=1))["kind"] == "Route qualification"
    )
    assert (
        play(changed, replace(SECOND, routes=("Different",)))["kind"]
        == "Contact needed"
    )
    with pytest.raises(Conflict):
        preview(packet, confirmed, book=changed)


@pytest.mark.parametrize(
    "selection",
    [
        APPROVE,
        Choice(verdict="approve", expires_on=TODAY - timedelta(days=1)),
        Choice(verdict="approve", organization="Different", expires_on=NEXT),
    ],
)
def test_invalid_access_does_not_apply_an_earlier_approval(store, selection):
    packet = source(f"{KNOWN}\n{TRAINING}", medium="transcript")
    assert len(packet.items) == 2
    with pytest.raises(ValueError):
        preview(packet, APPROVE, selection, book=store.read(), run_id=store.run_id)
    assert not store.path.exists()


def test_cannot_replace_an_explicit_meeting_date():
    packet = source(TRAINING.replace("next week", "on 2026-09-21"), medium="transcript")
    assert packet.items[0].expires_on == TODAY + timedelta(days=5)
    with pytest.raises(ValueError):
        preview(packet, Choice(verdict="approve", expires_on=NEXT))


def test_stale_preview_cannot_overwrite_manual_feedback(store):
    old = store.read()
    staged = preview(
        source(f"{KNOWN}\n{REGISTERED}"),
        APPROVE,
        APPROVE,
        book=old,
        run_id=store.run_id,
    )
    store.append(
        fact("assign"), ae=REP, decision=FIRST, today=TODAY, revision=old.revision
    )
    data = store.path.read_bytes()
    with pytest.raises(Conflict):
        store.commit_review(staged, revision=old.revision)
    assert store.path.read_bytes() == data


@pytest.mark.parametrize("wrong", ["client", "scope", "run"])
def test_commit_refuses_a_foreign_preview(store, wrong):
    current = store.read()
    foreign = Memory(
        client="Other" if wrong == "client" else current.client,
        scope="Other" if wrong == "scope" else current.scope,
    )
    updated = preview(
        source(REGISTERED),
        APPROVE,
        book=foreign,
        run_id="Other" if wrong == "run" else store.run_id,
    )
    with pytest.raises(Conflict):
        store.commit_review(updated, revision=current.revision)
    assert not store.path.exists()


def test_unreviewed_suggestions_cannot_be_committed():
    packet = source(REGISTERED)
    with pytest.raises(ValueError):
        preview(packet, SKIP)
    with pytest.raises(Conflict):
        preview(packet)
    with pytest.raises(ValueError):
        source(KNOWN, observed_on=NEXT)


def test_one_shared_meeting_has_one_withdrawal_across_decisions():
    packet = source(TRAINING, medium="transcript")
    approved = Choice(verdict="approve", expires_on=NEXT)
    saved = preview(packet, approved)
    with pytest.raises(Conflict):
        preview(packet, approved, book=saved, decision=SECOND)
    undone = saved.record(
        fact("withdraw", target_id=saved.events[0].id),
        ae=REP,
        agency=FIRST.agency,
        decision_id=FIRST.id,
        run_id="initial",
        today=TODAY,
    )
    assert play(undone, SECOND)["kind"] == "Route qualification"


def test_exclusions_use_agency_scope_and_late_meetings_preserve_pending_outcomes():
    packet = source("I do not cover Commerce.")
    saved = preview(packet, APPROVE)
    with pytest.raises(Conflict):
        preview(packet, APPROVE, book=saved, decision=SECOND)
    assert play(saved, SECOND)["kind"] == "Reassign"
    early = replace(FIRST, deadline=NEXT)
    pending = BLANK.record(
        fact("executed"),
        ae=REP,
        agency=early.agency,
        decision_id=early.id,
        run_id="first",
        today=TODAY,
    )
    too_late = preview(
        source(TRAINING, medium="transcript"),
        Choice(verdict="approve", expires_on=NEXT),
        book=pending,
        decision=early,
    )
    assert play(too_late, early)["kind"] == "Awaiting outcome"


def test_other_pursuit_shows_changed_date_even_when_play_type_stays_the_same():
    from agents.leadgen.pursuit_plays import review

    later = preview(
        source(TRAINING, medium="transcript"),
        Choice(verdict="approve", expires_on=NEXT),
    )
    earlier = preview(
        source(
            "Taylor Example: I am training East Devices on 2026-09-18.",
            medium="transcript",
        ),
        APPROVE,
        book=later,
    )
    before, after = (
        review((FIRST, SECOND), book, ae=REP, today=TODAY)["rows"][1]
        for book in (later, earlier)
    )
    assert before["kind"] == after["kind"] == "Meeting introduction"
    assert before["action"] != after["action"] and "September 18" in after["action"]
