"""AE-MEETINGS-066. Private, exact-route meeting plans and debrief replay."""

from dataclasses import replace
from datetime import timedelta

import pytest

from agents.leadgen.pursuit_meetings import brief, meeting_key, meetings
from agents.leadgen.pursuit_memory import Conflict, MeetingAnswer, Memory
from tests.test_pursuit_plays import (
    BLANK,
    FIRST,
    NEXT,
    ORG,
    REP,
    SECOND,
    TODAY,
    add,
    fact,
    play,
)

DAY = timedelta(days=1)
OTHER = "Morgan Example"


def schedule(book=BLANK, day=NEXT, org=ORG, **kwargs):
    return add(book, "meeting", organization=org, expires_on=day, **kwargs)


def plan(book, *rows, ae=REP, today=TODAY, day=NEXT, org=ORG):
    return brief(
        rows or (FIRST,),
        book,
        ae=ae,
        today=today,
        meeting_id=meeting_key(book, ae, org, day),
    )


def test_same_session_has_one_stable_identity_and_all_origins_until_withdrawn():
    book = schedule()
    first = book.events[0].id
    book = schedule(book, org="EAST  Devices", ae="TAYLOR   Example", decision=SECOND)
    second = book.events[1].id
    book = schedule(schedule(book, org=f"{ORG} West"), ae=OTHER)
    book = add(book, "relationship", organization=ORG, expires_on=NEXT)
    sessions = meetings(book, ae=REP, today=TODAY)
    assert len(sessions) == 2
    assert sessions[0].event_ids == (first, second)
    assert sessions[0].organization == ORG
    assert sessions[0].id == meeting_key(book, REP.lower(), ORG.upper(), NEXT)
    assert sessions[0].id != sessions[1].id
    for alternative in (
        meeting_key(book, OTHER, ORG, NEXT),
        meeting_key(book, REP, ORG, NEXT + DAY),
        meeting_key(
            Memory(client=book.client.lower(), scope=book.scope), REP, ORG, NEXT
        ),
        meeting_key(
            Memory(client=book.client, scope=book.scope.upper()), REP, ORG, NEXT
        ),
    ):
        assert sessions[0].id != alternative
        with pytest.raises(Conflict):
            brief((FIRST,), book, ae=REP, today=TODAY, meeting_id=alternative)
    book = add(book, "withdraw", target_id=first)
    remaining = plan(book).meeting
    assert remaining.id == sessions[0].id and remaining.event_ids == (second,)
    book = add(book, "withdraw", decision=SECOND, target_id=second)
    with pytest.raises(Conflict):
        plan(book)


def test_sort_past_sessions_separately_and_never_restore_expired_access():
    book = schedule(day=TODAY)
    book = schedule(schedule(book, day=TODAY + DAY), day=NEXT)
    today = TODAY + 30 * DAY
    book = book.record(
        fact("meeting", observed_on=today, expires_on=today, organization=ORG),
        ae=REP,
        decision_id=FIRST.id,
        agency=FIRST.agency,
        run_id="two",
        today=today,
    )
    assert [m.day for m in meetings(book, ae=REP, today=TODAY)] == [
        TODAY,
        TODAY + DAY,
        NEXT,
    ]
    assert [m.day for m in meetings(book, ae=REP, today=today)] == [
        today,
        NEXT,
        TODAY + DAY,
        TODAY,
    ]
    assert plan(book, day=TODAY, today=today).agenda
    assert play(book, today=today - DAY)["kind"] == "Route qualification"
    with pytest.raises(Conflict):
        plan(book, day=TODAY, today=today + DAY)


def test_one_meeting_yields_ranked_cross_agency_asks_and_explicit_holds():
    # The fourth ask must survive the first three shown in the UI.
    first = replace(FIRST, agency="Port", deadline=NEXT + DAY)
    other = replace(SECOND, agency="City", deadline=NEXT + 3 * DAY, contacts=())
    forecast = replace(
        FIRST,
        id="c" * 64,
        agency="Transit",
        title="Station refit",
        window_end=NEXT,
        contacts=(),
    )
    open_ended = replace(
        SECOND, id="d" * 64, agency="Airport", title="Tower inspection", contacts=()
    )
    protected = replace(FIRST, id="e" * 64, title="Radio refresh", deadline=NEXT + DAY)
    unrelated = replace(FIRST, id="f" * 64, routes=(f"{ORG} Inc",))
    rows = (forecast, other, protected, first, unrelated, open_ended)
    book = schedule()
    book = add(book, "assign", decision=other)
    book = add(
        book, "registered", decision=protected, ae=OTHER, note="Confidential partner."
    )
    result = plan(book, *rows)
    assert result == plan(book, *reversed(rows))
    assert [t.decision for t in result.agenda] == [first, other, forecast, open_ended]
    assert [t.owner for t in result.agenda] == ["", REP, "", ""]
    assert result.agenda[0].ask == "Which site is next?"
    assert str(first.deadline) in result.agenda[0].why
    assert "Projected window" in result.agenda[2].why
    assert "deadline" not in result.agenda[2].why.lower()
    assert "No confirmed deadline" in result.agenda[3].why
    assert len({topic.ask for topic in result.agenda}) == 4
    assert all(t.ask.endswith("?") and t.ask.count("?") == 1 for t in result.agenda)
    assert [h.decision for h in result.held] == [protected]
    assert "partner" in result.held[0].reason
    assert "Confidential" not in str(result)
    assert OTHER not in str(result)
    assert unrelated.id not in str(result)


def test_at_equal_dates_prefer_route_contact_then_assigned_then_stable_identity():
    a = replace(FIRST, title="Same")
    b = replace(SECOND, title="Same")
    c = replace(a, id="c" * 64, contacts=())
    d = replace(a, id="d" * 64)
    book = add(add(schedule(), "assign", decision=c), "assign", decision=b)
    assert [t.decision for t in plan(book, d, c, b, a).agenda] == [b, a, d, c]
    with pytest.raises(ValueError, match="Ambiguous"):
        plan(book, a, a)


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"deadline": NEXT}, "deadline"),
        ({"deadline": TODAY}, "deadline"),
        ({"window_end": NEXT - DAY}, "projected window"),
        ({"blocked": "Review rejected."}, "rejected"),
        ({"status": "Notice review / Hold"}, "hold"),
        ({"status": "Opportunity thesis / Watch"}, "watch"),
        ({"status": "Awarded or closed"}, "closed"),
        ({"evidence": ()}, "source"),
        ({"requirement": "unknown"}, "requirement"),
        ({"routes": ()}, "role"),
    ],
)
def test_review_gates_cannot_be_overridden_by_scheduling(changes, reason):
    result = plan(schedule(), replace(FIRST, **changes))
    assert not result.agenda
    assert reason in result.held[0].reason.lower()


def test_proposed_route_and_an_unbound_contact_do_not_supply_proof():
    missing = replace(SECOND, routes=("Unrelated",))
    book = schedule()
    assert not plan(book, missing).agenda and not plan(book, missing).held
    assert not plan(
        add(book, "route", decision=missing, ae=OTHER, organization=ORG), missing
    ).held
    result = plan(add(book, "route", decision=missing, organization=ORG), missing)
    assert not result.agenda and "role" in result.held[0].reason
    assert plan(book, replace(missing, routes=(ORG,))).agenda


@pytest.mark.parametrize(
    ("kind", "reason", "attrs"),
    [
        ("assign", "another seller", {"ae": OTHER}),
        ("excluded", "territory", {}),
        ("route_blocked", "already tried", {"organization": ORG}),
        ("stopped", "stopped", {"ae": OTHER}),
        ("executed", "result", {}),
        ("conversation", "answer", {}),
        ("advanced", "milestone", {}),
    ],
)
def test_holds_remain_inspectable_without_private_sources(kind, reason, attrs):
    book = add(schedule(), kind, source="Private record", note="Do not copy.", **attrs)
    result = plan(book)
    assert not result.agenda and reason in result.held[0].reason
    assert "Private" not in str(result) and "Do not copy" not in str(result)
    assert OTHER not in str(result)
    book = add(book, "withdraw", target_id=book.events[-1].id, ae=attrs.get("ae", REP))
    assert plan(book).agenda


def test_other_organizations_and_other_sellers_cannot_change_this_route():
    alt = "Western Devices"
    book = schedule(schedule(day=TODAY, org=alt))
    book = add(book, "route_blocked", organization=alt)
    book = add(book, "route_blocked", organization=ORG, ae=OTHER)
    row = replace(FIRST, routes=(alt, ORG))
    assert plan(book, row).agenda[0].ask == row.contacts[0].ask
    assert not plan(book, row, org=alt, day=TODAY).agenda
    book = add(book, "assign", ae=OTHER)
    assert not plan(book, row).agenda
    book = add(book, "assign")
    assert plan(book, row).agenda[0].owner == REP


def test_wrong_route_unverified_or_multiple_questions_get_one_grounded_ask():
    for candidate in (
        replace(FIRST.contacts[0], organization="Other"),
        replace(FIRST.contacts[0], source_url=""),
        replace(FIRST.contacts[0], ask="Who? What?"),
        replace(FIRST.contacts[0], ask="What next?"),
        replace(FIRST.contacts[0], ask="Ask who at example@example.org?"),
    ):
        topic = plan(schedule(), replace(FIRST, contacts=(candidate,))).agenda[0]
        assert (
            topic.ask
            == "Who at Commerce can confirm the requirements for Console retrofit?"
        )
    assert "installation" in plan(add(schedule(), "installed")).agenda[0].ask
    assert "staff" in plan(add(schedule(), "partner_needed")).agenda[0].ask
    assert "still needs" in plan(add(schedule(), "known")).agenda[0].ask


def test_elapsed_debrief_replays_dated_observations_with_current_assessment_gates():
    book = schedule(day=TODAY)
    before = plan(book, day=TODAY)
    book = book.record(
        fact("installed", observed_on=NEXT),
        ae=REP,
        decision_id=FIRST.id,
        agency=FIRST.agency,
        run_id="two",
        today=NEXT,
    )
    assert plan(book, day=TODAY, today=NEXT) == before
    for stale in (
        replace(FIRST, deadline=NEXT),
        replace(FIRST, window_end=NEXT - DAY),
        replace(FIRST, blocked="Withdrawn."),
    ):
        assert not plan(book, stale, day=TODAY, today=NEXT).agenda


@pytest.mark.parametrize(
    ("kind", "ae", "fields"),
    [
        ("assign", OTHER, {}),
        ("registered", OTHER, {}),
        ("stopped", OTHER, {}),
        ("excluded", REP, {}),
        ("route_blocked", REP, {"organization": ORG}),
    ],
)
def test_new_restrictions_still_hold_on_retrospective_answers(kind, ae, fields):
    book = schedule(day=TODAY)
    book = book.record(
        fact(kind, observed_on=NEXT, **fields),
        ae=ae,
        decision_id=FIRST.id,
        agency=FIRST.agency,
        run_id="two",
        today=NEXT,
    )
    assert plan(book, day=TODAY).agenda
    result = plan(book, day=TODAY, today=NEXT)
    assert not result.agenda and len(result.held) == 1
    assert OTHER not in str(result)


@pytest.mark.parametrize("kind", ["executed", "advanced", "conversation"])
def test_scheduling_another_session_cannot_clear_a_pending_step(kind):
    book = schedule(add(BLANK, kind), decision=SECOND)
    assert not plan(book).agenda
    assert plan(book, SECOND).agenda


def test_same_day_debrief_cannot_rewrite_questions_or_skip_an_open_follow_up():
    book = schedule(day=TODAY)
    before = plan(book, day=TODAY)
    kwargs = {
        "ae": REP,
        "decision_id": FIRST.id,
        "agency": FIRST.agency,
        "run_id": "one",
        "today": TODAY,
    }
    answer = MeetingAnswer(
        meeting_id=before.meeting.id,
        origin=before.meeting.event_ids[0],
        question=before.agenda[0].ask,
        follow_up="Review the buyer’s requirement.",
        due_on=NEXT,
    )
    book = book.record(fact("conversation"), meeting=answer, **kwargs)
    answer_id = book.events[-1].id
    book = schedule(book)
    assert plan(book, day=TODAY) == before
    assert plan(book, day=TODAY, today=NEXT) == before
    assert not plan(book).agenda and "follow-up" in plan(book).held[0].reason
    assert plan(book, SECOND).agenda
    book = book.record(fact("executed"), done_for=answer_id, **kwargs)
    assert plan(book, day=TODAY) == before
    assert "result" in plan(book).held[0].reason
    book = add(book, "route", organization=ORG)
    assert plan(book).agenda
