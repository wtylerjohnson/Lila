"""AE-MEETINGS-066. Answers and commitments on the synthetic meeting trial."""

import json
from dataclasses import replace
from datetime import date, timedelta

import pytest

from agents.leadgen.pursuit_debrief import (
    answers,
    finish_followup,
    open_followups,
    record_answer,
)
from agents.leadgen.pursuit_intake import Choice, scan, stage
from agents.leadgen.pursuit_meetings import brief, meeting_key
from agents.leadgen.pursuit_memory import (
    Conflict,
    Event,
    Memory,
    Observation,
    Store,
    digest,
)
from agents.leadgen.pursuit_plays import review
from tests.test_research_buying_event import evidence_case, make_run
from tools.pursuit_trial import AE, ORGANIZATION, RUN_ID, scenario

TODAY = date(2028, 2, 29)
DAY = timedelta(days=1)
ROWS, BOOK = scenario(TODAY)
DISPATCH, FAILOVER = ROWS[:2]
OTHER = "Morgan Ellis"
NOTE = "The project engineer can confirm the interface."
TASK = "Send the engineer the interface checklist."


def answer(book=BOOK, row=DISPATCH, *, rows=ROWS, **changes):
    options = {
        "ae": AE,
        "today": TODAY,
        "meeting_id": meeting_key(book, AE, ORGANIZATION, TODAY),
        "decision_id": row.id,
        "kind": "conversation",
        "note": NOTE,
        "run_id": RUN_ID,
    }
    return record_answer(rows, book, **(options | changes))


def tasks(book, *, rows=ROWS, today=TODAY, ae=AE):
    return open_followups(rows, book, today=today, ae=ae)


def finish(book, task_id, *, rows=ROWS, **changes):
    options = {
        "ae": AE,
        "today": TODAY,
        "decision_id": DISPATCH.id,
        "done_for": task_id,
        "run_id": RUN_ID,
    }
    return finish_followup(rows, book, **(options | changes))


def amend(book, kind, *, ae=AE, **fields):
    return book.record(
        Observation(
            kind=kind, observed_on=TODAY, source="Review", note="Correction", **fields
        ),
        ae=ae,
        agency=DISPATCH.agency,
        decision_id=DISPATCH.id,
        run_id=RUN_ID,
        today=TODAY,
    )


@pytest.mark.parametrize(
    "kind", ["conversation", "executed", "advanced", "registered", "route_blocked"]
)
def test_answer_preserves_shared_meeting_but_uses_the_selected_decision_and_ask(kind):
    session = meeting_key(BOOK, AE, ORGANIZATION, TODAY)
    plan = brief(ROWS, BOOK, ae=AE, today=TODAY, meeting_id=session)
    # The calendar entry was captured on Dispatch. The seller answered Failover.
    updated = answer(row=FAILOVER, kind=kind, today=TODAY + DAY)
    event = updated.events[-1]
    assert updated.events[:-1] == BOOK.events
    assert event.kind == kind and event.note == NOTE and event.observed_on == TODAY
    assert event.decision_id == FAILOVER.id and event.agency == FAILOVER.agency
    assert event.ae == AE and event.run_id == RUN_ID
    assert event.meeting.meeting_id == session
    assert event.meeting.origin == plan.meeting.event_ids[0]
    assert event.meeting.question == next(
        t.ask for t in plan.agenda if t.decision == FAILOVER
    )
    assert event.organization == (ORGANIZATION if kind == "route_blocked" else "")
    assert answers(updated, ae=AE, today=TODAY, meeting_id=session) == {
        FAILOVER.id: event
    }
    assert not answers(updated, ae=OTHER, today=TODAY, meeting_id=session)
    assert tasks(updated) == ()
    with pytest.raises(ValueError):
        finish(updated, event.id, decision_id=FAILOVER.id)


@pytest.mark.parametrize("held", ROWS[4:], ids=lambda row: row.subject_id)
def test_cannot_answer_a_protected_reassigned_expired_or_unverified_topic(held):
    with pytest.raises(ValueError):
        answer(row=held)


def test_meeting_requires_the_same_client_scope_seller_day_and_visible_decision():
    for foreign_id in (
        meeting_key(Memory(client="Other", scope=BOOK.scope), AE, ORGANIZATION, TODAY),
        meeting_key(Memory(client=BOOK.client, scope="other"), AE, ORGANIZATION, TODAY),
        meeting_key(BOOK, AE, ORGANIZATION, TODAY + DAY),
        meeting_key(BOOK, AE, "Summit Integration West", TODAY),
    ):
        with pytest.raises(ValueError):
            answer(meeting_id=foreign_id)
    with pytest.raises(ValueError):
        answer(ae=OTHER)
    with pytest.raises(ValueError):
        answer(rows=ROWS[1:])
    with pytest.raises(ValueError):
        answer(rows=(*ROWS, DISPATCH))
    with pytest.raises(ValueError):
        answer(amend(BOOK, "withdraw", target_id=BOOK.events[0].id))


def test_date_of_meeting_controls_both_replay_window_and_task_start():
    rows = (replace(DISPATCH, deadline=None),)
    with pytest.raises(ValueError):
        answer(rows=rows, today=TODAY - DAY)
    with pytest.raises(ValueError):
        answer(rows=rows, today=TODAY + 31 * DAY)
    book = answer(rows=rows, today=TODAY + 30 * DAY, follow_up=TASK, due_on=TODAY)
    (task,) = tasks(book, rows=rows, today=TODAY + 31 * DAY)
    assert task.answer.observed_on == task.answer.meeting.due_on == TODAY
    assert not task.hold


@pytest.mark.parametrize(
    "changes",
    [
        {"kind": "assign"},
        {"note": "  "},
        {"follow_up": TASK},
        {"due_on": TODAY},
        {"follow_up": TASK, "due_on": TODAY - DAY},
        {"follow_up": TASK, "due_on": DISPATCH.deadline},
        {"follow_up": TASK, "due_on": DISPATCH.deadline + DAY},
        {"follow_up": TASK, "due_on": TODAY, "kind": "registered"},
        {"follow_up": TASK, "due_on": TODAY, "kind": "route_blocked"},
    ],
)
def test_invalid_outcome_or_commitment_is_rejected(changes):
    with pytest.raises(ValueError):
        answer(**changes)


def test_projected_last_day_is_inclusive_but_firm_deadlines_are_exclusive():
    last = DISPATCH.deadline
    rows = (replace(DISPATCH, deadline=None, window_end=last),)
    assert tasks(answer(rows=rows, follow_up=TASK, due_on=last), rows=rows)
    with pytest.raises(ValueError):
        answer(rows=rows, follow_up=TASK, due_on=last + DAY)
    assert tasks(answer(follow_up=TASK, due_on=last - DAY))


def test_tasks_sort_by_commitment_and_stay_private_when_a_decision_leaves():
    first = answer(follow_up=TASK, due_on=TODAY + 2 * DAY)
    second = answer(first, FAILOVER, follow_up="Confirm test date.", due_on=TODAY)
    early, late = tasks(second)
    assert early.decision == FAILOVER and early.answer == second.events[-1]
    assert late.decision == DISPATCH and late.answer == first.events[-1]
    assert early.organization == late.organization == ORGANIZATION
    assert late.answer.meeting.follow_up == TASK
    assert not early.hold and not late.hold
    assert tasks(second, ae="  JORDAN   lee ") == (early, late)
    assert tasks(second, ae=OTHER) == ()
    assert tasks(second, rows=ROWS[1:]) == (early,)
    assert tasks(finish(second, late.answer.id)) == (early,)


def test_reassignment_shares_neither_the_original_task_nor_authority_to_complete_it():
    book = answer(follow_up=TASK, due_on=TODAY)
    reassigned = amend(book, "assign", ae=OTHER)
    for ae in (AE, OTHER):
        assert not tasks(reassigned, ae=ae)
        with pytest.raises(ValueError):
            finish(reassigned, book.events[-1].id, ae=ae)
    restored = amend(
        reassigned, "withdraw", target_id=reassigned.events[-1].id, ae=OTHER
    )
    assert tasks(restored) == tasks(book)
    with pytest.raises(ValueError):
        tasks(book, rows=(DISPATCH, DISPATCH))


def test_new_holds_keep_commitment_visible_but_prevent_execution():
    book = answer(follow_up=TASK, due_on=TODAY + DAY)
    for current, rows, today in (
        (book, ROWS, DISPATCH.deadline),
        (book, (replace(DISPATCH, deadline=TODAY + DAY),), TODAY),
        (book, (replace(DISPATCH, blocked="Evidence withdrawn."),), TODAY),
        (book, (replace(DISPATCH, routes=("Another supplier",)),), TODAY),
        (amend(book, "registered", ae=OTHER), ROWS, TODAY),
        (amend(book, "stopped", ae=OTHER), ROWS, TODAY),
        (amend(book, "excluded"), ROWS, TODAY),
        (amend(book, "route_blocked", organization=ORGANIZATION), ROWS, TODAY),
        (amend(book, "withdraw", target_id=BOOK.events[0].id), ROWS, TODAY),
    ):
        (task,) = tasks(current, rows=rows, today=today)
        assert task.hold and task.answer == book.events[-1]
        with pytest.raises(ValueError):
            finish(current, task.answer.id, rows=rows, today=today)


def test_next_play_reflects_commitment_without_copying_private_details():
    book = answer(follow_up=TASK, due_on=TODAY + DAY)
    projected = review(ROWS, book, ae=AE, today=TODAY)
    dispatch = projected["selected"]
    assert dispatch["kind"] == "Follow-up due" and not dispatch["ask"]
    assert str(TODAY + DAY) in dispatch["action"]
    assert TASK not in str(projected["rows"]) and NOTE not in str(projected["rows"])
    held = review(ROWS, amend(book, "stopped"), ae=AE, today=TODAY)
    assert held["selected"]["kind"] == "Follow-up on hold"
    assert not held["selected"]["ask"]
    done = finish(book, book.events[-1].id)
    after = review(ROWS, done, ae=AE, today=TODAY)
    assert after["selected"]["kind"] != "Follow-up due"
    assert after["metrics"]["Action taken"] == 1


def test_completion_is_bound_to_one_open_task_and_reversible_by_correction():
    book = answer(follow_up=TASK, due_on=TODAY + DAY)
    original = book.events[-1]
    with pytest.raises(ValueError):
        answer(book)
    with pytest.raises(ValueError):
        answer(book, kind="advanced", note="Another version.")
    for options in ({"ae": OTHER}, {"decision_id": FAILOVER.id}, {"rows": ROWS[1:]}):
        with pytest.raises(ValueError):
            finish(book, original.id, **options)
    done = finish(book, original.id)
    completion = done.events[-1]
    assert completion.kind == "executed" and completion.done_for == original.id
    assert completion.decision_id == DISPATCH.id and completion.meeting is None
    assert not tasks(done)
    with pytest.raises(ValueError, match="completion"):
        amend(done, "withdraw", target_id=original.id)
    with pytest.raises(ValueError):
        finish(done, original.id)
    reopened = amend(done, "withdraw", target_id=completion.id)
    assert tasks(reopened) == tasks(book)
    removed = amend(reopened, "withdraw", target_id=original.id)
    assert not tasks(removed)
    with pytest.raises(ValueError):
        finish(removed, original.id)
    corrected = answer(removed, note="The project engineer needs a diagram first.")
    assert corrected.events[:-1] == removed.events
    assert corrected.events[-1].meeting_id == original.meeting_id
    assert corrected.events[-1].id != original.id


def test_validation_checks_event_content_and_references_even_after_rehashing():
    book = answer(follow_up=TASK, due_on=TODAY)
    saved = book.model_dump(mode="json")
    saved["events"][-1]["meeting"]["question"] = "Different question?"
    with pytest.raises(ValueError):
        Memory.model_validate(saved)

    for history in (book, finish(book, book.events[-1].id)):
        data = history.model_dump(mode="json")
        event = data["events"][-1]
        # A valid digest cannot turn an assignment into a meeting or open task.
        assignment = next(e for e in BOOK.events if e.kind == "assign")
        if event["meeting"]:
            event["meeting"]["origin"] = assignment.id
        else:
            event["done_for"] = assignment.id
        payload = Event.model_validate(event).identity_data()
        event["id"] = digest(
            [book.client, book.scope, len(history.events) - 1, payload]
        )
        with pytest.raises(ValueError):
            Memory.model_validate(data)


def review_source(book, run_id, decision):
    source = scan(
        "We are already tracking this.",
        medium="email",
        label="Trial",
        observed_on=TODAY,
        today=TODAY,
        ae=AE,
        agency=decision.agency,
        routes=decision.routes,
    )
    return stage(
        source,
        (Choice(verdict="approve"),),
        book=book,
        decision=decision,
        ae=AE,
        run_id=run_id,
        today=TODAY,
    )


@pytest.mark.parametrize("legacy", [1, 2])
def test_locked_store_preserves_legacy_history_answers_tasks_and_later_source_reviews(
    tmp_path, legacy
):
    store = Store(tmp_path, make_run(*evidence_case()))
    book = store.append(
        Observation(
            kind="meeting",
            observed_on=TODAY,
            expires_on=TODAY,
            organization=ORGANIZATION,
            source="Calendar",
            note="Confirmed.",
        ),
        ae=AE,
        decision=DISPATCH,
        today=TODAY,
        revision=store.read().revision,
    )
    if legacy == 2:
        store.commit_review(
            review_source(book, store.run_id, FAILOVER), revision=book.revision
        )
        book = store.read()
    raw = json.loads(store.path.read_bytes())
    assert raw["version"] == f"pursuit-memory.v{legacy}"
    assert all("meeting" not in e and "done_for" not in e for e in raw["events"])
    staged = answer(book, run_id=store.run_id, follow_up=TASK, due_on=TODAY)
    done = finish(staged, staged.events[-1].id, run_id=store.run_id)
    with pytest.raises(Conflict):
        store.commit_result(done, revision=book.revision)
    with pytest.raises(Conflict):
        store.commit_result(answer(book, run_id="wrong-run"), revision=book.revision)
    assert store.read() == book
    store.commit_result(staged, revision=book.revision)
    assert store.read() == staged
    assert staged.version == "pursuit-memory.v3"
    assert staged.events[:-1] == book.events and staged.reviews == book.reviews
    assert len(tasks(store.read())) == 1
    with pytest.raises(Conflict):
        store.commit_result(done, revision=book.revision)
    store.commit_result(done, revision=staged.revision)
    assert store.read() == done and not tasks(done)
    reviewed = review_source(done, store.run_id, DISPATCH)
    store.commit_review(reviewed, revision=done.revision)
    assert store.read() == reviewed and reviewed.version == "pursuit-memory.v3"
    assert reviewed.events[: len(done.events)] == done.events


def test_removing_a_duplicate_capture_keeps_the_single_logical_session_alive():
    duplicate = amend(
        BOOK, "meeting", organization=ORGANIZATION.upper(), expires_on=TODAY
    )
    book = answer(duplicate, follow_up=TASK, due_on=TODAY + DAY)
    first, second = [e for e in duplicate.events if e.kind == "meeting"]
    for removed, remaining in ((first, second), (second, first)):
        updated = amend(book, "withdraw", target_id=removed.id)
        assert tasks(updated) == tasks(book)
        assert not tasks(finish(updated, book.events[-1].id))
        withdrawn = amend(updated, "withdraw", target_id=remaining.id)
        assert tasks(withdrawn)[0].hold


def test_registration_shares_the_partner_hold_without_sharing_private_meeting_details():
    history = answer(kind="registered")
    own = review(ROWS, history, ae=AE, today=TODAY)["selected"]
    colleague = review(ROWS, history, ae=OTHER, today=TODAY)["selected"]
    assert own["kind"] == colleague["kind"] == "Partner protected"
    assert NOTE in str(own) and NOTE not in str(colleague)
    assert history.events[-1].meeting.question not in str(colleague)
