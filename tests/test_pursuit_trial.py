"""AE-MEETINGS-066. Exercise the real agenda rules with fictional records."""

import sys
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

from agents.leadgen.pursuit_meetings import brief, meetings
from agents.leadgen.pursuit_memory import Memory, digest
from tools.pursuit_trial import AE, CLIENT, ORGANIZATION, main, scenario

TODAY = date(2028, 2, 29)


def test_trial_is_repeatable_across_resets_and_rolls_with_the_calendar():
    rows, book = scenario(TODAY)
    assert (rows, book) == scenario(TODAY)
    assert book.client == CLIENT == "Harbor Systems"
    assert book.scope == digest({"mode": "all", "agencies": []})
    assert Memory.model_validate_json(book.model_dump_json()) == book
    assert len({d.agency for d in rows}) == len({d.id for d in rows}) == len(rows) == 8
    tomorrow = TODAY + timedelta(days=1)
    next_rows, fresh = scenario(tomorrow)
    assert [d.id for d in rows] == [d.id for d in next_rows]
    assert all(a.deadline < b.deadline for a, b in zip(rows, next_rows))
    assert meetings(fresh, ae=AE, today=tomorrow)[0].day == tomorrow
    for row in rows:
        (person,) = row.contacts
        assert person.name and row.routes == (person.organization,)
        assert row.requirement and row.evidence
        assert all(
            url.startswith("https://example.org/trial/")
            for url in (person.source_url, *row.evidence)
        )


def test_trial_surfaces_four_source_bound_asks_and_explains_four_holds():
    rows, book = scenario(TODAY)
    assert AE == "Jordan Lee"
    (meeting,) = meetings(book, ae=AE, today=TODAY)
    assert meeting.day == TODAY
    assert meeting.organization == ORGANIZATION == "Summit Integration"
    assert not meetings(book, ae="Morgan Ellis", today=TODAY)
    plan = brief(rows[::-1], book, ae=AE, today=TODAY, meeting_id=meeting.id)
    assert [topic.decision.subject_id for topic in plan.agenda] == [
        "dispatch",
        "failover",
        "expansion",
        "coverage",
    ]
    assert len({topic.ask for topic in plan.agenda}) == 4
    for topic in plan.agenda:
        (person,) = topic.decision.contacts
        assert person.organization == ORGANIZATION
        assert (
            topic.ask == person.ask
            and topic.ask.endswith("?")
            and topic.ask.count("?") == 1
        )
    holds = {h.decision.subject_id: h.reason.lower() for h in plan.held}
    assert "partner" in holds["recording"]
    assert "assigned" in holds["headsets"]
    assert "deadline" in holds["power"]
    assert "organization" in holds["paging"]


def test_trial_runner_binds_only_loopback_without_environment_discovery(monkeypatch):
    app = Mock()
    monkeypatch.setitem(
        sys.modules, "ui.pursuit_trial", SimpleNamespace(create_app=lambda: app)
    )
    main()
    app.run.assert_called_once_with(
        host="127.0.0.1", port=8322, debug=False, use_reloader=False, load_dotenv=False
    )
