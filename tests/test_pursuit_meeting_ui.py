"""AE-MEETINGS-066. Native assessment to a signed answer, completion and correction."""

from datetime import timedelta
from html.parser import HTMLParser

import pytest

pytest.importorskip("flask")
from werkzeug.datastructures import MultiDict

from agents.leadgen.pursuit_inputs import decisions
from agents.leadgen.pursuit_meetings import brief, meetings
from agents.leadgen.pursuit_memory import Memory, Observation
from agents.leadgen.pursuit_plays import review
from tests import test_pursuit_review as manual
from tests.test_leadgen_from_assess import _partner, _run
from tests.test_research_buying_event import NOW
from ui import server

operator = manual.operator
TODAY = NOW.date()
DAY = timedelta(days=1)
PATH = "/pursuits/meeting"
AE = "Sam Example"
NOTE = "A private reply <script>alert('secret')</script>"
TASK = "Prepare recovery objectives for the buyer."


class Page(HTMLParser):
    def __init__(self, response):
        super().__init__()
        self.link = ""
        self.forms = {}
        self.fields = {}
        self.feed(response.text)

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if tag == "a" and data.get("href", "").startswith(PATH + "?"):
            self.link = data["href"]
        if tag == "form":
            self.fields = {}
        if tag == "input" and data.get("type") == "hidden":
            self.fields[data["name"]] = data["value"]

    def handle_endtag(self, tag):
        if tag == "form" and self.fields.get("action"):
            self.forms[self.fields["action"]] = self.fields


def schedule(op, day=TODAY):
    form = manual.entry(manual.page(op), expires_on=day.isoformat())
    assert op.client.post("/pursuits", data=form).status_code == 303
    link = Page(manual.page(op)).link
    assert link and not Page(manual.page(op, "Other")).link
    response = op.client.get(link)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'none'" in response.headers["Content-Security-Policy"]
    return link, response


@pytest.fixture
def answer(operator):
    _link, result = schedule(operator)
    (d,) = decisions(operator.run, today=TODAY)
    assert d.ask in result.text and d.ask in manual.page(operator).text
    assert d.requirement in result.text and d.evidence[0] in result.text
    return {
        **Page(result).forms["answer"],
        "kind": "conversation",
        "note": NOTE,
        "follow_up": TASK,
        "due_on": (TODAY + DAY).isoformat(),
    }


def test_complete_and_correct_from_the_same_workstation(operator, answer):
    op = operator
    response = op.client.post(PATH, data=answer)
    assert response.status_code == 303
    assert op.client.post(PATH, data=answer).status_code == 409
    updated = op.client.get(response.location)
    assert NOTE not in updated.text and "&lt;script&gt;" in updated.text
    assert "View updated play" in updated.text and TASK in updated.text
    assert "answer" not in Page(updated).forms
    current = manual.page(op)
    assert TASK in current.text and "Follow-up due" in current.text
    assert TASK not in manual.page(op, "Other").text
    complete = Page(current).forms["complete"]
    assert (
        op.client.post("/pursuits", data={**complete, "done_for": "0" * 64}).status_code
        == 403
    )
    assert op.client.post("/pursuits", data=complete).status_code == 303
    assert op.client.post("/pursuits", data=complete).status_code == 409
    assert "complete" not in Page(manual.page(op)).forms
    history = op.store.read().events
    assert history[-1].done_for == history[-2].id
    for event in reversed(history[-2:]):
        form = manual.entry(manual.page(op), "withdraw", target_id=event.id)
        assert op.client.post("/pursuits", data=form).status_code == 303
    assert "Meeting introduction" in manual.page(op).text
    assert op.snapshot["run"] == op.run.model_dump(mode="json")


@pytest.mark.parametrize(
    "field",
    [
        "ae",
        "client_name",
        "run_id",
        "decision_id",
        "meeting_id",
        "topic_id",
        "revision",
        "token",
    ],
)
def test_signed_meeting_fields(operator, answer, field):
    before = operator.store.path.read_bytes()
    assert (
        operator.client.post(PATH, data={**answer, field: "changed"}).status_code == 403
    )
    assert operator.store.path.read_bytes() == before


def test_withhold_when_origin_run_clock_or_milestone_is_invalid(
    operator, answer, monkeypatch
):
    op = operator
    foreign = op.client.post(
        PATH, data=answer, headers={"Origin": "https://example.org"}
    )
    assert foreign.status_code == 403
    dup = MultiDict(answer)
    dup.add("kind", "advanced")
    assert op.client.post(PATH, data=dup).status_code == 409
    for change in (
        {"kind": "stopped"},
        {"question": "Replace question?"},
        {"due_on": ""},
        {"due_on": "bad"},
        {"note": " "},
        {"kind": "registered"},
    ):
        r = op.client.post(PATH, data=answer | change)
        assert r.status_code == 400 and 'role="alert"' in r.text
    op.snapshot["state"] = "superseded"
    assert op.client.post(PATH, data=answer).status_code == 409
    op.snapshot["state"] = "current"
    monkeypatch.setattr(server, "_utc_today", lambda: TODAY + DAY)
    assert op.client.post(PATH, data=answer).status_code == 403
    assert len(op.store.read().events) == 1


def test_upcoming_then_elapsed_brief_stops_offering_introductions(
    operator, monkeypatch
):
    link, future = schedule(operator, TODAY + DAY)
    assert 'id="copy"' in future.text and "answer" not in Page(future).forms
    monkeypatch.setattr(server, "_utc_today", lambda: TODAY + DAY * 2)
    past = operator.client.get(link)
    assert "Record the results" in past.text and "answer" in Page(past).forms
    assert 'id="copy"' not in past.text and 'id="print"' not in past.text
    assert "Meeting introduction" not in manual.page(operator).text


def test_watch_decision_has_identical_hold_on_play_and_meeting():
    run = _run(partners=[_partner()])
    rows = decisions(run, today=run.as_of.date())
    (row,) = rows
    assert "Watch" in row.status
    book = Memory(client=run.client_name, scope="all").record(
        Observation(
            kind="meeting",
            source="Trial",
            note="Training",
            observed_on=run.as_of.date(),
            expires_on=run.as_of.date(),
            organization=row.routes[0],
        ),
        ae=AE,
        decision_id=row.id,
        agency=row.agency,
        run_id=run.run_id,
        today=run.as_of.date(),
    )
    args = {"ae": AE, "today": run.as_of.date()}
    play = review(rows, book, **args)["selected"]
    plan = brief(rows, book, meeting_id=meetings(book, **args)[0].id, **args)
    assert not plan.agenda and not play["ask"] and play["kind"] == "On hold"
    assert play["reason"] == plan.held[0].reason
