"""AE-PURSUITS-064. Replay seller facts, never change public evidence or authority."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta

import pytest

from agents.leadgen.pursuit_inputs import Contact, Decision, decisions
from agents.leadgen.pursuit_memory import Conflict, Memory, Observation, Store, digest
from agents.leadgen.pursuit_plays import review
from tests.test_research_buying_event import NOW, evidence_case, make_run, ref

TODAY = NOW.date()
NEXT = TODAY + timedelta(days=4)
REP = "Taylor Example"
ORG = "East Devices"
FIRST = Decision(
    "a" * 64,
    "Console retrofit",
    "Commerce",
    "family-1",
    "Research",
    "Digital console interfaces",
    "Which interfaces are required?",
    (ORG,),
    (
        Contact(
            "Leslie Example", ORG, "Which site is next?", "https://example.org/owner"
        ),
    ),
    ("https://example.org/console",),
)
SECOND = replace(FIRST, id="b" * 64, title="New console", subject_id="family-2")
BLANK = Memory(client="Company", scope="all")


def fact(kind, **fields):
    return Observation(
        **dict(
            {
                "kind": kind,
                "observed_on": TODAY,
                "source": "Review call",
                "note": "Seller confirmed this in the review.",
            },
            **fields,
        )
    )


def add(book, kind, *, ae=REP, decision=FIRST, **fields):
    return book.record(
        fact(kind, **fields),
        ae=ae,
        decision_id=decision.id,
        agency=decision.agency,
        run_id="one",
        today=TODAY,
    )


def play(book, d=FIRST, ae=REP, today=TODAY):
    return review((d,), book, ae=ae, today=today)["selected"]


def test_meeting_reorders_only_exact_paths_and_expires():
    meeting = add(BLANK, "meeting", organization="EAST  Devices", expires_on=NEXT)
    assert play(BLANK)["kind"] == "Route qualification"
    assert play(meeting)["kind"] == "Meeting introduction"
    assert play(meeting, SECOND)["kind"] == "Meeting introduction"
    assert play(meeting)["ask"] == "Which site is next?"
    assert "Which site" not in play(add(meeting, "installed"))["ask"]
    other = replace(
        FIRST, contacts=(replace(FIRST.contacts[0], organization="Elsewhere"),)
    )
    assert "Which site" not in play(meeting, other)["ask"]
    assert (
        play(meeting, replace(SECOND, routes=("East Devices II",)))["kind"]
        == "Contact needed"
    )
    assert play(meeting, ae="Riley")["kind"] == "Route qualification"
    assert play(meeting, today=NEXT)["kind"] == "Meeting introduction"
    assert (
        play(meeting, today=NEXT + timedelta(days=1))["kind"] == "Route qualification"
    )
    assert play(meeting, replace(FIRST, deadline=NEXT))["kind"] == "Route qualification"
    assert (
        play(meeting, replace(FIRST, window_end=TODAY))["kind"] == "Route qualification"
    )
    assert play(meeting, replace(FIRST, blocked="Expired"))["kind"] == "On hold"


def test_exact_relationship_reaches_a_second_decision_after_route_is_proposed():
    d = replace(SECOND, routes=())
    book = add(BLANK, "relationship", organization=ORG, expires_on=NEXT)
    assert play(book, d)["kind"] == "Research"
    book = add(book, "route", decision=d, organization=ORG)
    assert play(book, d)["kind"] == "Warm introduction"
    assert play(book, d, ae="Someone else")["kind"] == "Research"


def test_known_partner_protection_and_exclusion_survive_later_updates():
    book = add(BLANK, "known")
    assert play(book)["kind"] == "Existing pursuit"
    book = add(book, "registered")
    book = add(book, "meeting", organization=ORG, expires_on=NEXT)
    assert play(book, ae="Other")["kind"] == "Partner protected"
    assert ORG not in play(book)["action"]
    assert play(book, SECOND)["kind"] == "Meeting introduction"
    book = add(book, "excluded")
    assert play(book, SECOND)["kind"] == "Reassign"
    assert play(book, SECOND, "Other")["kind"] == "Route qualification"
    assert (
        play(book, replace(SECOND, agency="Commerce Northwest"))["kind"]
        == "Meeting introduction"
    )
    assert play(add(book, "stopped"), ae="Other")["kind"] == "Stopped"


def test_five_unrelated_contacts_never_close_a_route_gap():
    contacts = tuple(
        Contact(
            f"Person {n}", "Other Supplier", "A different ask", "https://example.org/"
        )
        for n in range(5)
    )
    result = play(BLANK, replace(FIRST, contacts=contacts))
    assert result["kind"] == "Contact needed" and ORG in result["action"]
    assert "Person" not in result["action"]
    book = add(BLANK, "route_blocked", organization=ORG)
    assert play(book)["kind"] == "Find another route"
    alt = replace(FIRST, routes=(ORG, "Other Supplier"), contacts=contacts)
    assert "Other Supplier" in play(book, alt)["action"]
    assert play(book, SECOND)["kind"] == "Route qualification"


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("partner_needed", "Delivery partner"),
        ("installed", "Expansion check"),
        ("executed", "Awaiting outcome"),
        ("conversation", "Follow up"),
        ("advanced", "Advanced"),
        ("stopped", "Stopped"),
    ],
)
def test_milestones_and_qualifications(kind, expected):
    book = add(BLANK, kind)
    assert play(book)["kind"] == expected
    assert play(book, replace(FIRST, blocked="Rejected"))["kind"] == "On hold"


def test_new_route_evidence_changes_action_without_rewriting_outcomes():
    book = add(add(BLANK, "accepted"), "executed")
    book = add(book, "executed", note="Another call.")
    assert play(book)["kind"] == "Awaiting outcome"
    book = add(book, "route_blocked", organization=ORG)
    assert play(book)["kind"] == "Find another route"
    book = add(book, "conversation")
    book = add(book, "meeting", organization="Alternative", expires_on=NEXT)
    book = add(book, "route", organization="Alternative")
    # A seller proposal can identify a path for research. Only an assessed
    # link makes that organization eligible for a meeting question.
    proposed = review((FIRST, SECOND), book, ae=REP, today=TODAY)
    assert proposed["selected"]["kind"] == "On hold"
    assert not proposed["selected"]["ask"]
    confirmed = replace(FIRST, routes=(ORG, "Alternative"))
    result = review((confirmed, SECOND), book, ae=REP, today=TODAY)
    assert result["selected"]["kind"] == "Meeting introduction"
    assert tuple(result["metrics"].values()) == (1, 1, 1, 0, 0)
    assert not any(review((FIRST,), book, ae="Other", today=TODAY)["metrics"].values())


@pytest.mark.parametrize(
    "fields",
    [
        {"kind": "meeting", "organization": ORG},
        {"kind": "relationship", "expires_on": NEXT},
        {"kind": "route_blocked"},
        {"kind": "known", "source": " "},
        {"kind": "stopped", "note": ""},
        {"kind": "executed", "observed_on": NEXT},
        {"kind": "known", "organization": ORG},
        {
            "kind": "meeting",
            "expires_on": TODAY - timedelta(days=1),
            "organization": ORG,
        },
        {"kind": "registered", "expires_on": NEXT},
        {"kind": "invented"},
        {"kind": "assign", "target_id": "b"},
    ],
)
def test_incomplete_or_impossible_observation_fails_closed(fields):
    with pytest.raises(ValueError):
        add(BLANK, **fields)


def test_same_source_new_run_new_route_private_memory_and_rollback(tmp_path):
    run = make_run(*evidence_case())
    (decision,) = decisions(run, today=TODAY)
    frozen = run.model_dump_json()
    store = Store(tmp_path, run)
    empty = store.read()
    assert not store.path.exists() and not list(tmp_path.iterdir())
    kwargs = {"ae": REP, "decision": decision, "today": TODAY}
    book = store.append(fact("registered"), revision=empty.revision, **kwargs)
    assert book == store.append(fact("registered"), revision=book.revision, **kwargs)
    with pytest.raises(Conflict):
        store.append(fact("known"), revision=empty.revision, **kwargs)
    event, refs, target = evidence_case()
    previous = next(c for c in event.claims if c.kind == "seller_route")
    text = previous.quote.replace("Example Supplier", "Different Supplier")
    claims = tuple(
        c.model_copy(update={"quote": text}) if c.kind == "seller_route" else c
        for c in event.claims
    )
    changed = event.model_copy(
        update={"supplier": "Different Supplier", "claims": claims}
    )
    refs = [
        ref("seller_route", text) if v.evidence_id == "seller_route" else v
        for v in refs
    ]
    newer = make_run(changed, refs, target)
    assert newer.run_id != run.run_id
    (refreshed,) = decisions(newer, today=TODAY)
    assert decision.id == refreshed.id
    other = Store(tmp_path, newer)
    assert refreshed.routes == ("Different Supplier",)
    assert play(other.read(), refreshed)["kind"] == "Partner protected"
    assert other.read().events[0].run_id == run.run_id
    undo = fact("withdraw", target_id=book.events[0].id)
    with pytest.raises(ValueError):
        other.append(undo, revision=book.revision, **dict(kwargs, ae="Other"))
    other.append(undo, revision=book.revision, **kwargs)
    assert not other.read().current(TODAY)
    assert len(other.read().events) == 2
    assert run.model_dump_json() == frozen
    assert list(store.path.parent.rglob(".history/**/*.json"))


def test_organization_and_territory_can_be_corrected_after_original_leaves(tmp_path):
    store = Store(tmp_path, make_run(*evidence_case()))

    def save(obs, decision):
        return store.append(
            obs, ae=REP, decision=decision, today=TODAY, revision=store.read().revision
        )

    for entry in [fact("excluded"), fact("meeting", organization=ORG, expires_on=NEXT)]:
        event = save(entry, FIRST).events[-1]
        undo = fact("withdraw", target_id=event.id)
        with pytest.raises(ValueError):
            save(undo, replace(SECOND, routes=("Other",), agency="Other"))
        assert play(store.read(), SECOND)["history"][0]["withdrawable"]
        assert not save(undo, SECOND).current(TODAY)


def test_scope_and_lookalike_clients_never_share_observations(tmp_path):
    from agents.assess.contracts import AssessScope

    run = make_run(*evidence_case())
    names = ["East West", "East/West"]
    a, b = [Store(tmp_path, run.model_copy(update={"client_name": n})) for n in names]
    other = Store(
        tmp_path,
        run.model_copy(
            update={
                "client_name": names[0],
                "scope": AssessScope(mode="agency", agencies=[{"name": "Army"}]),
            }
        ),
    )
    assert len({a.path, b.path, other.path}) == 3
    a.append(
        fact("known"), ae=REP, decision=FIRST, today=TODAY, revision=a.read().revision
    )
    for different in (b, other):
        assert not different.read().events
        different.path.parent.mkdir(exist_ok=True, parents=True)
        different.path.write_bytes(a.path.read_bytes())
        with pytest.raises(ValueError):
            different.read()
    damaged = a.path.read_bytes().replace(b"Review call", b"altered")
    a.path.write_bytes(damaged)
    with pytest.raises(ValueError):
        a.append(
            fact("known"), ae=REP, decision=FIRST, today=TODAY, revision=digest({})
        )
    assert a.path.read_bytes() == damaged


def test_two_writers_do_not_clobber_each_other(tmp_path):
    store = Store(tmp_path, make_run(*evidence_case()))
    revision = store.read().revision

    def save(name):
        try:
            store.append(
                fact("assign"), ae=name, decision=FIRST, today=TODAY, revision=revision
            )
            return True
        except Conflict:
            return False

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(save, [REP, "Other"])) == [False, True]
    assert len(store.read().events) == 1


def test_supplier_question_is_bound_to_the_original_decision_and_organization():
    question = "Does East Devices intend to accept another supplier for this retrofit?"
    d = replace(FIRST, contacts=(), ask=question)
    assert play(BLANK, d)["ask"] == question
    book = add(BLANK, "relationship", organization=ORG, expires_on=NEXT)
    assert play(book, d)["ask"] == question
    assert (
        play(book, replace(d, ask="Does East DevicesPlus accept another supplier?"))[
            "ask"
        ]
        != "Does East DevicesPlus accept another supplier?"
    )
    assert play(book, replace(d, routes=(ORG, "Another")))["ask"] != question
    book = add(book, "route_blocked", organization=ORG)
    book = add(book, "route", organization="Another")
    assert play(book, d)["ask"] != question
    assert play(book, d)["kind"] == "Contact needed"
