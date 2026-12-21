"""AE-PURSUITS-064, 2026-12-21: preserve source, decision and gate boundaries."""

import json
from dataclasses import FrozenInstanceError
from datetime import date, timedelta

import pytest

from agents.assess.contracts import (
    AssessRun,
    CoverageStatus,
    IntelligenceStatus,
    OpportunityThesis,
)
from agents.assess.research_subjects import canonical, make_subject
from agents.leadgen.press import run_press
from agents.leadgen.pursuit_inputs import decisions
from tests.test_leadgen_from_assess import (
    NOW,
    _evidence,
    _live_bid_now,
    _live_research,
    _partner,
    _run,
    _sam_coverage,
)
from tests.test_research_buying_event import evidence_case, make_run, ref


def _one(run, today=None):
    (row,) = decisions(run, today=today or run.as_of.date())
    return row


def _bound_case():
    event, refs, target = evidence_case()
    raw = json.loads(target.evidence[0].excerpt)
    raw["organization"] = target.organization
    return (
        event,
        refs,
        target.model_copy(update={"evidence": (ref("contact", canonical(raw)),)}),
    )


def _rebind(run, **changes):
    raw = run.model_dump(mode="json")
    for row in [raw, raw["live"], raw["horizon"], raw["partners"]]:
        row.update(changes)
    return AssessRun.model_validate(raw)


def _reviewed(**changes):
    run = make_run(*evidence_case())
    raw = run.model_dump(mode="json")
    subject = raw["research"]["items"][0]
    overlay = json.loads(subject["reviewed_overlay_json"])
    for field in ("status", "priority", "reviewed_at"):
        if field in changes:
            overlay["research"][field] = changes.pop(field)
    subject["reviewed_overlay_json"] = canonical({**overlay, **changes})
    return AssessRun.model_validate(raw)


def test_live_family_survives_route_run_and_amendment_changes_only():
    first = _one(_run())
    amended = _run(live=[_live_bid_now(notice_id="N2")], partners=[_partner()])
    revision = _one(_rebind(amended, run_id="R2"))
    assert first.id == revision.id and len(first.id) == 64
    assert revision.routes == ("Example Reseller",)
    assert revision.evidence == (
        "https://sam.gov/opp/N2/view",
        "https://www.usaspending.gov/award/SEWP-1",
    )
    assert first.routes == () and first.contacts == ()
    assert "Hold" in first.status and "Watch" in revision.status
    assert _one(_rebind(amended, client_name="Test.co")).id != first.id
    assert _one(_rebind(amended, scope={"mode": "all"})).id != first.id
    assert _one(_run(live=[_live_bid_now(record_id="L2")])).id != first.id
    with pytest.raises(FrozenInstanceError):
        revision.title = "overwrite"


def test_exact_edges_only_and_no_duplicate_partner_decisions():
    partner = _partner()
    retired = partner.model_copy(
        update={
            "partner_id": "P2",
            "status": IntelligenceStatus.RETIRED,
            "partner_name": "Inactive supplier",
        }
    )
    run = _run(
        live=[_live_bid_now(), _live_bid_now(record_id="L2", notice_id="N2")],
        partners=[partner, retired],
    )
    first, second = decisions(run, today=NOW.date())
    assert first.routes == ("Example Reseller",)
    assert first.title == second.title and not second.routes
    assert retired.partner_name not in repr(first)


def test_closed_or_unsupported_notices_remain_visible_and_blocked():
    raw = _live_research().model_dump(mode="json")
    raw.update(classification="awarded_or_closed", recommendation="no_bid")
    closed = type(_live_research()).model_validate(raw)
    assert _one(_run(live=[closed])).blocked
    assert _one(_run(live=[_live_research()])).blocked
    assert _one(_run(), today=date(2026, 10, 1)).blocked
    assert _one(_run(coverage=[_sam_coverage(CoverageStatus.FAILED)])).blocked
    assert _one(_rebind(_run(), approval_status="rejected")).blocked
    with pytest.raises(ValueError, match="precedes"):
        decisions(_run(), today=NOW.date() - timedelta(days=1))


def test_thesis_window_end_cannot_become_a_response_deadline():
    thesis = OpportunityThesis(
        thesis_id="H1",
        title="Service expansion",
        predicted_event="Possible new site",
        agency="DHS",
        lifecycle_stage="early_signal",
        projected_window={"label": "September", "end": "2026-09-30"},
        evidence=[_evidence(kind="agency_forecast", tier="program")],
        inference_chain="Planning document",
        falsifier="Requirement withdrawn",
        watch_trigger="Check plan",
        monitoring_cadence="monthly",
        evidence_strength="early",
    )
    run = _run(live=[], horizon=[thesis], partners=[_partner(linked=("H1",))])
    row = _one(run)
    assert row.routes and not row.deadline and row.window_end == date(2026, 9, 30)
    assert _one(run, today=date(2026, 10, 1)).blocked


def test_in_memory_press_retains_buyer_supplier_distinction_and_permissions():
    run = make_run(*_bound_case())
    before = run.model_dump_json()
    receipt = run_press(assess=run)
    row = _one(run)
    (contact,) = row.contacts
    assert not row.blocked and row.routes == ("Example Supplier",)
    assert (
        contact.organization == "MDA Enterprise IT"
        and contact.organization not in row.routes
    )
    assert contact.name == "Jordan Example" and contact.ask == row.ask
    assert contact.source_url in row.evidence
    assert "jordan@example.mil" not in repr(row) and "2025550101" not in repr(row)
    assert run.model_dump_json() == before
    assert run_press(assess=run) == receipt
    assert receipt.leads[0].communication_permission == "none"
    assert _one(run, today=row.deadline).blocked
    assert not _one(run, today=row.deadline + timedelta(days=100)).contacts


@pytest.mark.parametrize("status", ["rejected", "deprioritized"])
def test_disposition_overrides_even_a_complete_buying_event(status):
    assert _one(_reviewed(status=status, priority=False)).blocked


def test_independent_investigation_does_not_inherit_parent_identity_or_route():
    run = make_run(*evidence_case())
    primary = _one(run)
    research = json.loads(run.research.items[0].reviewed_overlay_json)["research"]
    sibling = {
        "investigation_id": "EVENT-42",
        "scope": "New deployment",
        "purpose": "expansion",
        "research": research,
    }
    updated = _reviewed(status="known_opportunity", investigations=[sibling])
    old, new = decisions(updated, today=run.as_of.date())
    assert old.id == primary.id and old.known
    assert new.id != old.id and not new.known and new.subject_id == old.subject_id
    assert not new.contacts and not new.routes and not new.deadline
    assert _one(_reviewed(buying_event=None)).id != primary.id


@pytest.mark.parametrize(
    "defect", ["listed", "invalid", "missing", "spoof", "unbound", "catchall"]
)
def test_unusable_or_misbound_contacts_are_omitted(defect):
    event, refs, target = _bound_case()
    raw = target.model_dump(mode="json")
    if defect == "listed":
        raw["channel_verification"]["dnc_status"] = "listed"
    elif defect == "invalid":
        raw["channel_verification"]["email_status"] = "invalid"
    elif defect == "missing":
        raw.pop("channel_verification")
    elif defect == "spoof":
        raw["source_url"] = "https://other.example/"
    elif defect == "unbound":
        raw["name"] = "Another Person"
    elif defect == "catchall":
        raw["channel_verification"]["domain_catchall"] = True
    row = _one(make_run(event, refs, type(target).model_validate(raw)))
    assert not row.contacts


@pytest.mark.parametrize("case", [evidence_case, _bound_case])
def test_a_buyer_cannot_be_relabelled_as_a_supplier_contact(case):
    event, refs, target = case()
    if case is evidence_case:
        assert not _one(make_run(event, refs, target)).contacts
    relabelled = target.model_copy(update={"organization": event.supplier})
    row = _one(make_run(event, refs, relabelled))
    assert row.routes == (event.supplier,) and not row.contacts


@pytest.mark.parametrize("provider_id", ["same", "other"])
def test_separate_provider_identity_requires_exact_contact_id(provider_id):
    event, refs, target = evidence_case()
    channels = json.loads(target.evidence[0].excerpt)
    channels["provider_contact_id"] = "same"
    identity = {
        "contact_id": provider_id,
        "name": target.name,
        "organization": target.organization,
    }
    target = target.model_copy(
        update={
            "source_kind": "apollo",
            "evidence": (
                ref("identity", canonical(identity)),
                ref("contact", canonical(channels)),
            ),
        }
    )
    assert bool(_one(make_run(event, refs, target)).contacts) == (provider_id == "same")


def test_supplier_name_requires_a_matching_claim():
    event, refs, target = evidence_case()
    row = _one(
        make_run(event.model_copy(update={"supplier": "Other Firm"}), refs, target)
    )
    assert row.blocked and not row.routes


def test_withdrawn_forecast_is_visible_and_blocked_without_overlay():
    run = make_run(*evidence_case())
    forecast = make_subject(
        "forecast",
        {
            "source": "agency_forecast",
            "source_id": "F1",
            "agency": "Agency",
            "url": "https://agency.gov/F1",
            "title": "Forecast item",
            "forecast_status": "withdrawn",
        },
        as_of=run.as_of,
    )
    raw = run.model_dump(mode="json")
    raw["research"]["items"] = [forecast.model_dump(mode="json")]
    row = _one(AssessRun.model_validate(raw))
    assert "withdrew" in row.blocked and not row.routes
