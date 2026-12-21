"""Operator-only, read-only card preparation. All people and approvals are synthetic."""

import json
from dataclasses import replace
from html.parser import HTMLParser
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from agents import review
from agents.golden_press import phone_policy
from agents.leadgen.pursuit_contacts import Candidate, Coverage
from tests.test_pursuit_contacts import contact_run
from tests.test_pursuit_review import entry, page
from tests.test_pursuit_review import operator as _operator_fixture
from tools import apollo_credits, apollo_targets, target_approval_check
from ui.pursuit_cards import _batch

ROLE = target_approval_check.role_key(
    "test-program", "Missile Defense Agency", "Cloud Architect"
)


class Links(HTMLParser):
    def __init__(self, response):
        super().__init__()
        self.card = self.plan = None
        self.feed(response.text)

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "a" and fields.get("class") == "card-link":
            self.card = fields["href"]
        if tag == "button" and fields.get("id") == "request-batch":
            self.plan = fields["data-source"]


operator = _operator_fixture


@pytest.fixture
def ready_op(operator, monkeypatch):
    monkeypatch.setenv(phone_policy.INCLUDE_MOBILE_ENV, "1")
    monkeypatch.setenv(apollo_credits.CREDIT_CAP_ENV, "45")
    monkeypatch.setattr(review, "target_gate_status", lambda *a, **kw: (True, []))
    monkeypatch.setattr(
        target_approval_check, "approved_roles", lambda *a, **kw: {ROLE}
    )
    monkeypatch.setattr(
        apollo_targets, "_http_post", lambda *a, **kw: pytest.fail("provider call")
    )

    def setup(count=5, missing=0, assign=True):
        op = operator
        op.run = contact_run(count, missing=missing)
        op.snapshot.update(run_id=op.run.run_id, run=op.run.model_dump(mode="json"))
        if assign:
            result = op.client.post(
                "/pursuits",
                data=entry(page(op), "assign", note="Private seller comment"),
            )
            assert result.status_code == 303
        return op

    return setup


def test_verified_card_and_no_added_lookup(ready_op):
    op = ready_op()
    before = op.store.read()
    draft = page(op)
    links = Links(draft)
    assert links.card and not links.plan
    assert "alex1@example.mil" not in draft.text
    resp = op.client.get(links.card)
    assert resp.status_code == 200
    assert (
        resp.headers["Cache-Control"] == "no-store"
        and resp.headers["Referrer-Policy"] == "no-referrer"
    )
    assert resp.text.count('class="person"') == 5
    assert "alex1@example.mil" in resp.text and "+12025550101" in resp.text
    assert "Private seller comment" not in resp.text
    assert "Contacts/Targets" in resp.text and "Internal pursuit card" in resp.text
    assert (
        "Start with Alex Example1, Cloud Architect at Missile Defense Agency"
        in resp.text
    )
    assert "whether to seek an introduction at Example Supplier" in resp.text
    assert "Contact needed" not in resp.text
    assert "Which VMware workloads and recovery objectives" in resp.text
    assert before == op.store.read()


def test_four_held_and_only_one_person_to_quote(ready_op):
    op = ready_op(4, 3)
    before = op.store.read()
    draft = page(op)
    assert "4 of 5" in draft.text and "Up to 9 credits" in draft.text
    links = Links(draft)
    assert not links.card and links.plan
    result = op.client.get(links.plan)
    assert result.status_code == 200
    quote = result.get_json()["request"]
    assert json.loads(quote.splitlines()[-1]) == [
        {"id": "person-5", "work_email": False, "phone": True}
    ]
    assert all(
        t not in quote for t in ["@", "Private seller comment", "Alex", "Sam", "Veeam"]
    )
    assert (
        op.client.get(links.plan.replace("view=estimate", "view=card")).status_code
        == 409
    )
    assert before == op.store.read()


def test_estimate_obeys_cap_and_rechecks_roles(ready_op, monkeypatch):
    op = ready_op(3, 2)
    link = Links(page(op)).plan
    assert link and "18 credits" in op.client.get(link).get_json()["request"]
    monkeypatch.setenv(apollo_credits.CREDIT_CAP_ENV, "17")
    assert not Links(page(op)).plan and op.client.get(link).status_code == 409
    monkeypatch.setenv(apollo_credits.CREDIT_CAP_ENV, "18")
    assert Links(page(op)).plan
    monkeypatch.setattr(
        target_approval_check, "approved_roles", lambda *a, **kw: {("wrong", *ROLE[1:])}
    )
    assert not Links(page(op)).plan and op.client.get(link).status_code == 409


@pytest.mark.parametrize(
    "defect",
    [
        "revoked",
        "stale",
        "other_ae",
        "stop",
        "hidden",
        "duplicate",
        "wrong_binding",
        "missing_run",
    ],
)
def test_card_links_are_bound_to_server_state(ready_op, monkeypatch, defect):
    op = ready_op()
    draft = page(op)
    link = Links(draft).card
    parts = urlsplit(link)
    query = {k: v[0] for k, v in parse_qs(parts.query).items()}
    if defect == "revoked":
        monkeypatch.setattr(review, "target_gate_status", lambda *a, **k: (False, []))
    elif defect == "stale":
        op.snapshot["state"] = "stale"
    elif defect == "other_ae":
        query["ae"] = "Another Seller"
    elif defect == "stop":
        assert (
            op.client.post("/pursuits", data=entry(draft, "stopped")).status_code == 303
        )
    elif defect == "hidden":
        monkeypatch.setenv(phone_policy.INCLUDE_MOBILE_ENV, "0")
    elif defect == "duplicate":
        query["binding"] = [query["binding"]] * 2
    elif defect == "wrong_binding":
        query["binding"] = "bogus"
    elif defect == "missing_run":
        del query["run_id"]
    result = op.client.get(parts.path, query_string=query)
    assert result.status_code == 409 and "alex1@" not in result.text


def test_no_preview_spend_without_owner(ready_op):
    op = ready_op(4, 1, False)
    draft = page(op)
    assert "Assign an AE" in draft.text and not Links(draft).plan
    assert not op.store.path.exists()


def test_same_person_two_decisions_once_with_both_fields(monkeypatch):
    monkeypatch.setenv(apollo_credits.CREDIT_CAP_ENV, "9")
    d1, d2 = (SimpleNamespace(id=i) for i in ("a", "b"))
    p = Candidate(
        "shared",
        "Alex Example",
        "Missile Defense Agency",
        "Cloud Architect",
        True,
        False,
        ("test-program",),
    )

    def batch(second):
        groups = {
            d.id: Coverage(False, (), 5, "", (c,)) for d, c in [(d1, p), (d2, second)]
        }
        return _batch([(d, {}, "") for d in (d1, d2)], groups, {ROLE}, {})

    both = batch(replace(p, needs_email=False, needs_phone=True))
    assert len(both.people) == 1 and both.projected == 9
    assert both.people[0].needs_email and both.people[0].needs_phone
    assert both.cards["a"].queued == both.cards["b"].queued == ("shared",)
    assert not batch(replace(p, name="Other person")).request
    assert not batch(replace(p, provider_id="alias")).request
    assert batch(p).projected == 1


def test_one_shared_mobile_and_an_email_only_contact_respect_one_cap(monkeypatch):
    d1, d2 = (SimpleNamespace(id=i) for i in ("a", "b"))
    phone = Candidate(
        "p1",
        "Alex Example",
        "Missile Defense Agency",
        "Cloud Architect",
        False,
        True,
        ("test-program",),
    )
    email = replace(
        phone,
        provider_id="p2",
        name="Morgan Example",
        needs_phone=False,
        needs_email=True,
    )
    groups = {
        "a": Coverage(False, (), 5, "", (phone,)),
        "b": Coverage(False, (), 5, "", (phone, email)),
    }
    items = [(d, {}, "") for d in (d1, d2)]
    monkeypatch.setenv(apollo_credits.CREDIT_CAP_ENV, "20")
    batch = _batch(items, groups, {ROLE}, {})
    assert batch.projected == 10
    assert json.loads(batch.request.splitlines()[-1]) == [
        {"id": "p1", "work_email": False, "phone": True},
        {"id": "p2", "work_email": True, "phone": False},
    ]
    monkeypatch.setenv(apollo_credits.CREDIT_CAP_ENV, "8")
    held = _batch(items, groups, {ROLE}, {})
    assert held.projected == 10 and held.blocked and not held.request
