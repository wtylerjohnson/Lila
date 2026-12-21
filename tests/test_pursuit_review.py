"""AE-PURSUITS-064, December 2026. Exercise real in-memory Press and form posts."""

import json
from html.parser import HTMLParser
from types import SimpleNamespace

import pytest

pytest.importorskip("flask")
from agents.leadgen.pursuit_memory import Store
from tests.test_research_buying_event import NOW, evidence_case, make_run
from ui import server


class Fields(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.fields = {}
        self.collect = False
        self.feed(page.get_data(as_text=True))

    def handle_starttag(self, tag, attrs):
        field = dict(attrs)
        if tag == "form":
            self.collect = field.get("id") == "feedback"
        if self.collect and tag == "input" and field.get("type") == "hidden":
            self.fields[field["name"]] = field.get("value", "")


@pytest.fixture
def operator(tmp_path, monkeypatch):
    run = make_run(*evidence_case())
    owner = SimpleNamespace(
        is_legacy_current=True,
        ref=SimpleNamespace(id="all"),
        sweep_status="current",
        phase="assess",
    )
    snapshot = {
        "exists": True,
        "state": "current",
        "run_id": run.run_id,
        "run": run.model_dump(mode="json"),
    }
    monkeypatch.setattr(
        server,
        "_workstation_catalog_for_slug",
        lambda slug: (run.client_name, SimpleNamespace(workstations=[owner])),
    )
    monkeypatch.setattr(
        server, "_assess_ledger_snapshot", lambda *args, **kwargs: snapshot
    )
    monkeypatch.setattr(server, "_utc_today", lambda: NOW.date())
    monkeypatch.setattr(server, "REVIEW_DIR", str(tmp_path / "data" / "review"))
    monkeypatch.setattr(server, "ROOT", str(tmp_path))
    return SimpleNamespace(
        client=server.app.test_client(),
        snapshot=snapshot,
        store=Store(server.REVIEW_DIR, run),
        owner=owner,
        run=run,
    )


def page(op, ae="Sam Example"):
    return op.client.get(
        "/pursuits", query_string={"client_name": op.run.client_name, "ae": ae}
    )


def entry(response, kind="meeting", **fields):
    body = Fields(response).fields
    body.update(
        kind=kind,
        note='Training <script>alert("oops")</script>',
        source="Seller call",
        observed_on=NOW.date().isoformat(),
    )
    if kind == "meeting":
        body.update(organization="Example Supplier", expires_on="2026-09-25")
    body.update(fields)
    return body


def test_view_save_replay_and_correct_without_taking_action(operator):
    op = operator
    start = page(op)
    assert start.status_code == 200 and "Contact needed" in start.text
    assert start.headers["Cache-Control"] == "no-store"
    # no-referrer makes Chromium send Origin: null on local form submission.
    assert start.headers["Referrer-Policy"] == "same-origin"
    assert '<meta name="referrer" content="same-origin">' in start.text
    assert not op.store.path.parent.exists()
    assert "jordan@example.mil" not in start.text
    assert "Select AE" in page(op, "").text
    assert op.client.post("/pursuits", data=entry(start, "assign")).status_code == 303
    assigned = page(op, "")
    assert "Owner · <b>Sam Example</b>" in assigned.text
    form = entry(assigned)
    response = op.client.post(
        "/pursuits",
        data=form,
        headers={"Origin": "http://localhost", "Sec-Fetch-Site": "same-origin"},
        follow_redirects=True,
    )
    assert response.status_code == 200 and "Meeting introduction" in response.text
    assert (
        "&lt;script&gt;" in response.text
        and '<script>alert("oops")' not in response.text
    )
    assert "Meeting introduction" not in page(op, "Riley").text
    assert op.client.post("/pursuits", data=form).status_code == 409
    assert len(op.store.read().events) == 2
    correction = entry(response, "withdraw", target_id=op.store.read().events[-1].id)
    assert op.client.post("/pursuits", data=correction).status_code == 303
    assert "Contact needed" in page(op).text
    assert op.snapshot["run"] == op.run.model_dump(mode="json")
    assert {p.name for p in op.store.path.parent.parent.parent.iterdir()} == {
        "pursuits"
    }


def test_feedback_never_served_as_an_artifact(operator):
    op = operator
    assert op.client.post("/pursuits", data=entry(page(op))).status_code == 303
    history = next(
        path
        for path in op.store.path.parent.glob(".history/**/*.json")
        if path.is_file()
    )
    link = op.store.path.parents[3] / "indirect.json"
    link.symlink_to(op.store.path)
    for file in (history, op.store.path, link):
        for route in ("/api/file", "/report"):
            result = op.client.get(route, query_string={"path": str(file)})
            assert result.status_code == 404 and "Training" not in result.text


@pytest.mark.parametrize("route", ["/api/file", "/report"])
def test_private_review_directory_is_case_insensitive(operator, route):
    op = operator
    assert op.client.post("/pursuits", data=entry(page(op))).status_code == 303
    current = op.store.path
    previous = next(
        path for path in current.parent.glob(".history/**/*.json") if path.is_file()
    )
    assert (
        op.client.post("/pursuits", data=entry(page(op), "assign")).status_code == 303
    )
    assert previous.read_bytes() != current.read_bytes()

    private = current.parents[1]
    review = private.parent
    for file in (previous, current):
        alias = review.parent / "ReViEw" / "PuRsUiTs" / file.relative_to(private)
        # Make both spellings refer to the same file on Linux as well as macOS.
        if not alias.exists():
            alias.parent.mkdir(parents=True, exist_ok=True)
            alias.hardlink_to(file)
        assert alias.samefile(file)
        result = op.client.get(route, query_string={"path": str(alias)})
        assert result.status_code == 404 and "Training" not in result.text

    ordinary = review / "pursuits-summary" / "summary.json"
    ordinary.parent.mkdir()
    ordinary.write_text('{"title": "Public summary"}')
    result = op.client.get(route, query_string={"path": str(ordinary)})
    assert result.status_code == 200 and "Public summary" in result.text


@pytest.mark.parametrize(
    "defect",
    [
        "stale",
        "scope",
        "other_client",
        "missing",
        "run",
        "wrong_ae",
        "tamper",
        "forged",
        "dated",
        "large",
        "other_host",
    ],
)
def test_guarded_operator_input(operator, defect):
    op = operator
    body = entry(page(op))
    headers = {}
    if defect == "stale":
        op.snapshot["state"] = "stale"
    elif defect == "scope":
        op.owner.ref.id = "agency_dhs"
    elif defect == "other_client":
        assert op.client.get("/pursuits?client_name=VEEAM").status_code == 409
        return
    elif defect == "missing":
        op.snapshot["exists"] = False
    elif defect == "run":
        op.snapshot["run_id"] = "replacement"
    elif defect == "wrong_ae":
        body["ae"] = "Someone else"
    elif defect == "tamper":
        body["decision_id"] = "wrong"
    elif defect == "forged":
        headers["Origin"] = "https://example.org"
    elif defect == "dated":
        body["expires_on"] = "2025-01-01"
    elif defect == "large":
        body["note"] = "X" * 18000
    elif defect == "other_host":
        headers["Host"] = "example.org"
    response = op.client.post("/pursuits", data=body, headers=headers)
    assert response.status_code in {400, 403, 409, 413}
    assert not op.store.path.exists()


@pytest.mark.parametrize("scope", ["all", "agency_dhs"])
def test_current_workstation_and_persisted_assessment(tmp_path, monkeypatch, scope):
    from tests.test_live_report_truth import _cutover_sweep, _persist, _seed_runtime

    sweep = _cutover_sweep()
    if scope == "agency_dhs":
        sweep["search_scope"] = {
            "mode": "focus",
            "agencies": [{"name": "Department of Homeland Security", "abbr": "DHS"}],
        }
    seed = _seed_runtime(tmp_path, monkeypatch, sweep)
    assert seed["binding"]["scope_designator"] == scope
    _persist(seed)
    for key, path in {
        "ROOT": tmp_path,
        "CLIENTS_DIR": tmp_path / "clients",
        "REPORT_DIR": tmp_path / "reports",
        "REVIEW_DIR": seed["review_dir"],
        "CLEANED_DIR": seed["cleaned_dir"],
        "ASSESS_RUN_DIR": seed["state_dir"],
    }.items():
        monkeypatch.setattr(server, key, str(path))
    op = SimpleNamespace(client=server.app.test_client(), run=seed["run"])
    today = op.run.as_of.date()
    monkeypatch.setattr(server, "_utc_today", lambda: today)
    review = seed["review_dir"] / "testco.review.json"
    packet = json.loads(review.read_text())
    review.write_text(json.dumps({**packet, "status": "pending"}))
    assert page(op).status_code == 409
    review.write_text(json.dumps({**packet, "status": "approved"}))
    start = page(op)
    assert start.status_code == 200
    form = entry(start, "assign", observed_on=today.isoformat())
    saved = op.client.post("/pursuits", data=form)
    assert saved.status_code == 303
    assigned = op.client.get(saved.location)
    assert assigned.status_code == 200 and "Owner · <b>Sam Example</b>" in assigned.text

    seed["sweep_path"].write_text(json.dumps({**sweep, "changed": True}))
    assert page(op).status_code == 409
