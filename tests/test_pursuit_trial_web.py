"""AE-MEETINGS-066. Exercise the isolated trial server without a workstation."""

import sys
from datetime import date
from html.parser import HTMLParser
from unittest.mock import Mock
from urllib.parse import parse_qsl, urlsplit

import pytest

pytest.importorskip("flask")

from agents.leadgen.pursuit_meetings import meetings
from tools.pursuit_trial import AE, CLIENT, ORGANIZATION, RUN_ID, main, scenario
from ui.pursuit_trial import create_app

TODAY = date(2026, 12, 21)


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LILA_ASSESS_RUN_DIR", str(tmp_path / "workstation"))
    monkeypatch.setitem(sys.modules, "ui.server", None)
    app = create_app(TODAY)
    app.testing = True
    yield app.test_client()
    assert not list(tmp_path.iterdir())


def test_lands_on_the_synthetic_meeting_with_only_trial_routes(local):
    response = local.get("/")
    assert response.status_code == 302
    assert response.headers["Cache-Control"] == "no-store"
    url = urlsplit(response.location)
    assert url.path == "/pursuits/meeting"
    rows, book = scenario(TODAY)
    (meeting,) = meetings(book, ae=AE, today=TODAY)
    params = dict(parse_qsl(url.query))
    assert params == {
        "client_name": CLIENT,
        "run_id": RUN_ID,
        "ae": AE,
        "decision_id": rows[0].id,
        "meeting_id": meeting.id,
    }
    page = local.get(response.location)
    assert page.status_code == 200
    assert ORGANIZATION in page.text
    assert all(row.ask in page.text for row in rows[:4])
    params.pop("meeting_id")
    assert local.get("/pursuits/intake", query_string=params).status_code == 200
    assert {r.rule for r in local.application.url_map.iter_rules()} == {
        "/",
        "/pursuits",
        "/pursuits/intake",
        "/pursuits/meeting",
    }


def test_trial_rejects_remote_hosts_peers_and_foreign_clients(local):
    for path in ("/", "/pursuits", "/pursuits/intake", "/pursuits/meeting"):
        assert local.get(path, base_url="http://example.org").status_code == 403
        assert (
            local.get(path, environ_overrides={"REMOTE_ADDR": "192.0.2.4"}).status_code
            == 403
        )
    assert (
        local.get("/pursuits", query_string={"client_name": CLIENT.lower()}).status_code
        == 409
    )
    denied = local.post(
        "/pursuits", data={"ae": AE}, headers={"Origin": "https://example.org"}
    )
    assert denied.status_code == 403
    assert denied.headers["Cache-Control"] == "no-store"


class FirstAnswer(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.fields = {}
        self.active = False
        self.feed(page.text)

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if tag == "form":
            self.active = not self.fields and data.get("action") == "/pursuits/meeting"
        if self.active and tag == "input" and data.get("type") == "hidden":
            self.fields[data["name"]] = data["value"]


def test_signed_answer_survives_navigation_but_stays_inside_one_trial(local):
    first = FirstAnswer(local.get("/", follow_redirects=True))
    rows, _ = scenario(TODAY)
    assert first.fields["topic_id"] == rows[0].id
    note = "Mira will confirm the gateway interface with the port."
    task = "Check the gateway specification with Mira."
    data = {
        **first.fields,
        "kind": "executed",
        "note": note,
        "follow_up": task,
        "due_on": "2026-12-22",
    }
    posted = local.post("/pursuits/meeting", data=data)
    assert posted.status_code == 303
    assert local.post("/pursuits/meeting", data=data).status_code == 409
    saved = local.get(posted.location)
    assert note in saved.text and task in saved.text
    assert FirstAnswer(saved).fields["topic_id"] == rows[1].id
    params = {"client_name": CLIENT, "ae": AE, "decision_id": rows[0].id}
    assert note in local.get("/pursuits", query_string=params).text
    fresh = create_app(TODAY).test_client()
    reset = fresh.get("/", follow_redirects=True)
    assert (
        note not in reset.text and FirstAnswer(reset).fields["topic_id"] == rows[0].id
    )
    assert note in local.get("/", follow_redirects=True).text


def test_cli_logs_status_without_seller_or_decision_parameters(monkeypatch):
    run = Mock()
    monkeypatch.setattr("werkzeug.serving.run_simple", run)
    main()
    assert run.call_args.args[:2] == ("127.0.0.1", 8322)
    handler = object.__new__(run.call_args.kwargs["request_handler"])
    handler.log = Mock()
    handler.path = "/pursuits?ae=Jordan+Lee&decision_id=example"
    handler.log_request(200)
    assert "Jordan" not in str(handler.log.call_args)
    assert "decision_id" not in str(handler.log.call_args)
