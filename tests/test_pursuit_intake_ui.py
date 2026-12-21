"""AE-INTAKE-065. Exercise signed forms through the local Flask application."""

import json
from html.parser import HTMLParser
from io import BytesIO

import pytest

pytest.importorskip("flask")
from werkzeug.datastructures import MultiDict

from tests import test_pursuit_review as manual
from tests.test_research_buying_event import NOW

operator = manual.operator
PATH = "/pursuits/intake"
DAY = NOW.date().isoformat()
REGISTERED = "We already have a registered partner."
KNOWN = "We are already tracking this."
SIGNATURE = "Private signature line"


class Form(HTMLParser):
    """Use the actual form bindings, including escaped JSON and signed choices."""

    def __init__(self, response, expected=""):
        super().__init__()
        self.fields = {}
        self.link = ""
        self.form_id = ""
        self.feed(response.text)
        if expected:
            assert self.form_id == expected, response.status_code

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if tag == "a" and data.get("href", "").startswith(PATH + "?"):
            self.link = data["href"]
        if tag == "form" and data.get("action") == PATH:
            self.form_id = data["id"]
        if tag == "input" and data.get("type") == "hidden":
            self.fields[data["name"]] = data["value"]


@pytest.fixture
def start(operator):
    link = Form(manual.page(operator)).link
    assert link and not Form(manual.page(operator, "")).link
    response = operator.client.get(link)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'none'" in response.headers["Content-Security-Policy"]
    return {**Form(response, "intake").fields, "medium": "email", "observed_on": DAY}


def submit(op, fields, status=200, **kwargs):
    response = op.client.post(PATH, data=fields, **kwargs)
    assert response.status_code == status, response.text[:200]
    return response


def test_mixed_review_replays_only_approved_fact(operator, start):
    original = operator.run.model_dump_json()
    body = {
        **start,
        "passage": f"{KNOWN}\n{REGISTERED}\n{SIGNATURE}",
        "label": 'Mail <script>alert("test")</script>',
    }
    scan = submit(operator, body)
    assert SIGNATURE not in scan.text
    assert "&lt;script&gt;" in scan.text and "<script>" not in scan.text
    choices = Form(scan, "choices").fields
    assert [i["kind"] for i in json.loads(choices["packet"])["items"]] == [
        "known",
        "registered",
    ]
    preview = submit(
        operator, {**choices, "decision_0": "reject", "decision_1": "approve"}
    )
    assert "Contact needed" in preview.text and "Partner protected" in preview.text
    confirmation = Form(preview, "confirm").fields
    revised = submit(operator, {**confirmation, "action": "revise"})
    assert Form(revised, "choices").fields["signature"] == choices["signature"]
    assert not operator.store.path.exists()
    result = submit(operator, {**confirmation, "action": "commit"}, 303)
    assert "Partner protected" in operator.client.get(result.location).text
    saved = operator.store.read()
    assert [e.note for e in saved.events] == [REGISTERED]
    assert len(saved.reviews) == 2
    assert all(s not in operator.store.path.read_text() for s in (KNOWN, SIGNATURE))
    assert operator.snapshot["run"] == json.loads(original)
    assert "Partner protected" in manual.page(operator, "Riley").text
    repeat = submit(
        operator,
        {
            **body,
            **Form(
                operator.client.get(Form(manual.page(operator)).link), "intake"
            ).fields,
        },
    )
    assert "Previously approved" in repeat.text and "Previously rejected" in repeat.text
    assert "Preview changes" not in repeat.text


def test_relative_meeting_requires_date_before_approval(operator, start):
    scan = submit(
        operator,
        {
            **start,
            "medium": "transcript",
            "passage": "Sam Example: I am training Example Supplier next week.",
        },
    )
    fields = Form(scan, "choices").fields
    assert 'name="date_0"' in scan.text
    fields["decision_0"] = "approve"
    failed = submit(operator, fields, 400)
    assert 'role="alert"' in failed.text and not operator.store.path.exists()
    preview = submit(
        operator,
        {
            **Form(failed, "choices").fields,
            "decision_0": "approve",
            "date_0": "2026-09-25",
        },
    )
    assert "Meeting introduction" in preview.text
    confirmation = Form(preview, "confirm").fields
    submit(operator, {**confirmation, "action": "commit", "date_0": "2026-09-26"}, 409)
    assert not operator.store.path.exists()
    submit(operator, {**confirmation, "action": "commit"}, 303)
    assert "Meeting introduction" in manual.page(operator).text
    assert "Meeting introduction" not in manual.page(operator, "Riley").text


def test_message_file_uses_header_date_and_checks_conflicts(operator, start):
    msg = (
        b"From: Sam Example <sam@example.org>\r\nSubject: Contract\r\n"
        b"Date: Tue, 15 Sep 2026 17:00:00 -0700\r\n\r\n" + REGISTERED.encode()
    )
    submit(operator, {**start, "file": (BytesIO(msg), "reply.eml")}, 400)
    scan = submit(
        operator, {**start, "observed_on": "", "file": (BytesIO(msg), "reply.eml")}
    )
    packet = json.loads(Form(scan, "choices").fields["packet"])
    assert packet["observed_on"] == "2026-09-15" and packet["medium"] == "email"
    assert packet["items"][0]["quote"] == REGISTERED
    assert not operator.store.path.exists()


@pytest.mark.parametrize(
    "payload, expected",
    [
        (b"\x00\xfasensitive bytes", 400),
        (b"A" * 600001, 413),
    ],
)
def test_bad_upload_does_not_echo_source(operator, start, payload, expected):
    response = submit(
        operator, {**start, "file": (BytesIO(payload), "bad.txt")}, expected
    )
    assert "sensitive bytes" not in response.text and not operator.store.path.exists()


@pytest.mark.parametrize(
    "defect",
    [
        "ae",
        "decision",
        "cross_site",
        "origin",
        "packet",
        "duplicate",
        "direct",
        "choice",
        "token",
        "run",
        "revision",
    ],
)
def test_no_write_on_unbound_or_stale_form(operator, start, defect):
    scan = submit(operator, {**start, "passage": REGISTERED})
    fields = {**Form(scan, "choices").fields, "decision_0": "approve"}
    preview = submit(operator, fields)
    body = {**Form(preview, "confirm").fields, "action": "commit"}
    headers = {}
    expected = 409
    if defect == "ae":
        body["ae"] = "Someone else"
        expected = 403
    elif defect == "decision":
        body["decision_id"] = "0" * 64
        expected = 403
    elif defect == "cross_site":
        headers["Sec-Fetch-Site"] = "cross-site"
        expected = 403
    elif defect == "origin":
        headers["Origin"] = "https://example.org"
        expected = 403
    elif defect == "packet":
        body["packet"] = body["packet"].replace(REGISTERED, "Changed.")
    elif defect == "duplicate":
        body = MultiDict(body)
        body.add("decision_0", "reject")
    elif defect == "direct":
        body = {**fields, "action": "commit"}
    elif defect == "choice":
        body["decision_0"] = "reject"
    elif defect == "token":
        body["token"] = manual.Fields(manual.page(operator)).fields["token"]
        expected = 403
    elif defect == "run":
        operator.snapshot["state"] = "stale"
    elif defect == "revision":
        saved = operator.client.post(
            "/pursuits", data=manual.entry(manual.page(operator), "assign")
        )
        assert saved.status_code == 303
    initial = operator.store.read()
    submit(operator, body, expected, headers=headers)
    assert operator.store.read() == initial


def test_two_attachments_are_not_blended(operator, start):
    data = MultiDict(start)
    data.add("file", (BytesIO(b"Team one"), "sales.txt"))
    data.add("file", (BytesIO(b"Team two"), "meeting.txt"))
    response = submit(operator, data, 400)
    assert "single source file" in response.text
    assert not operator.store.path.exists()
