"""Current assessment only. The examples use synthetic retained records."""

import json
from datetime import timedelta

import pytest

from agents.assess.contracts import AssessRun, EvidenceRef, GateStatus
from agents.assess.investigation_inputs import _apollo_channels, _reference
from agents.assess.research_subjects import canonical
from agents.golden_press import phone_policy, targets_store
from agents.leadgen import pursuit_inputs
from agents.leadgen.pursuit_contacts import coverage, coverage_many
from agents.leadgen.pursuit_inputs import decisions
from agents.leadgen.targets import LeadTarget
from tests.test_research_buying_event import evidence_case, make_run
from tests.test_upstream_research import NOW


def _target(i, *, phone=True, email=True, changes=None):
    saved = {
        "contact_id": f"person-{i}",
        "spec_id": "recovery",
        "join_record_ids": ["test-program", "other-record"],
        "title": "Cloud Architect",
        "organization": "Missile Defense Agency",
        "name": f"Alex Example{i}",
        "email": f"alex{i}@example.mil" if email else "",
        "email_status": "verified" if email else "unknown",
        "screen": {"state": "accepted", "findings": []},
        "provenance": {
            "class": "apollo",
            "source": "apollo.people_bulk_match",
            "retrieved_at": NOW.date().isoformat(),
        },
        "phones": phone_policy.from_enrichment(
            {
                "mobile_phone": [
                    {
                        "sanitized_number": f"+120255501{i:02d}",
                        "status_cd": "valid_number",
                        "dnc_status_cd": "not_found",
                    }
                ]
            },
            observed_at=NOW.isoformat(),
        )
        if phone
        else [],
    }
    rows, _ = targets_store.admissible({"contacts": [saved]})
    saved = {**rows[0], **(changes or {})}
    channels, _ = _apollo_channels(saved, NOW)
    url = "https://app.apollo.io/#/contacts/" + saved["contact_id"]
    refs = tuple(
        EvidenceRef.model_validate(
            _reference(record, source=label, url=url, kind="web_lead", primary=False)
        )
        for label, record in [
            ("Apollo saved contact", saved),
            ("Apollo saved contact channels", channels),
        ]
    )
    proof = None
    if "verified_at" in channels or "verified_on" in channels:
        proof = {
            k: channels[k]
            for k in (
                "verified_at",
                "verified_on",
                "email_status",
                "phone_type",
                "phone_status",
                "dnc_status",
            )
            if k in channels
        }
        proof["evidence_id"] = refs[1].evidence_id
    return LeadTarget(
        name=saved["name"],
        role=saved["title"],
        organization=saved["organization"],
        source_kind="apollo",
        source_url=url,
        email=channels["email"],
        phone=channels["phone"],
        channel_verification=proof,
        evidence=refs,
        contact_status="Saved contact",
        route="Technical team",
        reason_to_contact="Confirm the recovery plan",
        next_ask="Who owns the data recovery testing?",
        authority_boundary="Routing only",
    )


def _run(targets, *, extra=None):
    run = make_run(*evidence_case()).model_dump(mode="json")
    subject = run["research"]["items"][0]
    item = json.loads(subject["reviewed_overlay_json"])
    item["targets"].extend(t.model_dump(mode="json") for t in targets)
    if extra is not None:
        item["investigations"] = [
            {
                "investigation_id": "other",
                "scope": "Other site",
                "purpose": "expansion",
                "research": item["research"],
                "targets": [t.model_dump(mode="json") for t in extra],
            }
        ]
    subject["reviewed_overlay_json"] = canonical(item)
    return AssessRun.model_validate(run)


def contact_run(count=5, *, missing=0):
    """A current assessment with count complete and missing phone-only gaps."""
    return _run([_target(i, phone=i <= count) for i in range(1, count + missing + 1)])


def _result(run, *, today=None):
    (decision,) = decisions(run, today=NOW.date())
    return coverage(run, today=today or NOW.date(), decision_id=decision.id)


def _phones(i=1, **changes):
    entry = json.loads(_target(i).evidence[0].excerpt)["phones"][0]
    return [{**entry, **changes}]


def test_five_exact_people_are_enough_without_any_live_or_storage_reads(monkeypatch):
    run = contact_run(5, missing=1)
    before = run.model_dump_json()
    monkeypatch.setattr(
        targets_store, "load", lambda *a, **k: pytest.fail("store access")
    )
    result = _result(run)
    assert result.ready and len(result.contacts) == 5
    assert result.missing == 0 and result.candidates == ()
    person = result.contacts[0]
    assert person.name == "Alex Example1" and person.role == "Cloud Architect"
    assert person.email == "alex1@example.mil" and person.phone == "+12025550101"
    assert person.source_url.endswith("person-1") and person.ask.endswith("?")
    assert person.join_ids == ("test-program",)
    assert person.email not in repr(result) and person.phone not in repr(result)
    assert person.email not in repr(decisions(run, today=NOW.date()))
    assert run.model_dump_json() == before


def test_plan_only_the_missing_fields_for_selected_people():
    run = _run(
        [
            _target(1),
            _target(2, phone=False),
            _target(3, email=False),
            _target(4, email=False, phone=False),
        ]
    )
    result = _result(run)
    assert not result.ready and result.missing == 4 and len(result.contacts) == 1
    assert [
        (c.provider_id, c.needs_email, c.needs_phone, c.join_ids)
        for c in result.candidates
    ] == [
        ("person-2", False, True, ("test-program",)),
        ("person-3", True, False, ("test-program",)),
        ("person-4", True, True, ("test-program",)),
    ]
    assert all(
        not hasattr(c, "email") and not hasattr(c, "phone") for c in result.candidates
    )


def test_review_never_counts_published_names_or_unrelated_contacts():
    run = _run([_target(1), _target(2), _target(3), _target(4)])
    assert _result(run).missing == 1
    assert _result(make_run(*evidence_case())).missing == 5


def test_case_sensitive_source_record_and_exact_review_binding(monkeypatch):
    run = _run([_target(1)], extra=[_target(2, phone=False)])
    first, second = decisions(run, today=NOW.date())
    assert first.subject_id == second.subject_id and first.id != second.id
    actual = pursuit_inputs.run_press
    calls = []

    def once(**kw):
        calls.append(kw)
        return actual(**kw)

    monkeypatch.setattr(pursuit_inputs, "run_press", once)
    rows = coverage_many(
        run, today=NOW.date(), decision_ids=[first.id, second.id, first.id, "absent"]
    )
    assert len(calls) == 1 and len(rows) == 3
    assert (
        rows[first.id].contacts[0].provider_id == "person-1"
        and not rows[first.id].candidates
    )
    assert (
        not rows[second.id].contacts
        and rows[second.id].candidates[0].provider_id == "person-2"
    )
    assert not rows["absent"].ready and rows["absent"].missing == 5


def test_expiry_rejection_and_privacy_switch_drop_all_rows(monkeypatch):
    run = contact_run(5, missing=1)
    assert _result(run).ready
    assert not _result(run, today=NOW.date() + timedelta(days=15)).contacts
    assert not _result(run, today=NOW.date() - timedelta(days=1)).contacts
    rejected = run.model_copy(update={"approval_status": GateStatus.REJECTED})
    assert not _result(rejected).contacts and not _result(rejected).candidates
    monkeypatch.setenv("LILA_TARGETING_INCLUDE_MOBILE", "off")
    hidden = _result(run)
    assert not hidden.ready and not hidden.contacts and not hidden.candidates
    assert "hidden" in hidden.reason


@pytest.mark.parametrize(
    "changes",
    [
        {"role_conflict": True},
        {"excluded_reason": "Former employee"},
        {"email_domain_catchall": True},
        {"email_status": "invalid"},
        {"email": "alex@gmail.com"},
        {"email": "office@example.gov"},
        {"organization": "Missile Defense Agency East"},
        {"screen": {"state": "rejected"}},
        {"screen": {"state": "pending_screen"}},
        {"screen": {"state": "accepted_with_flags", "findings": [{"rule_id": "S4"}]}},
        {"join_record_ids": ["TEST-PROGRAM"]},
        {"join_record_ids": []},
        {"provenance": {"class": "operator", "retrieved_at": "2026-09-16"}},
        {"provenance": {"class": "apollo", "retrieved_at": "2026-09-17"}},
        {"provenance": {"class": "apollo", "retrieved_at": "2026-06-01"}},
        {
            "field_provenance": {
                "title": {"class": "operator", "retrieved_at": "2026-09-16"}
            }
        },
    ],
)
def test_missing_or_unsupported_employment_does_not_trigger_a_lookup(changes):
    result = _result(_run([_target(1, changes=changes)]))
    assert not result.contacts and not result.candidates and result.missing == 5


@pytest.mark.parametrize(
    "changes",
    [
        {"dnc_status_cd": "found"},
        {"dnc_status_cd": "listed"},
        {"dnc_status_cd": "not_supplied"},
        {"status_cd": "invalid"},
        {"status_cd": "unknown"},
        {"observed_at": "2026-09-17"},
        {"observed_at": "bad date"},
        {"observed_at": "2026-06-01"},
    ],
)
def test_bad_mobile_is_not_an_excuse_for_rebuying(changes):
    result = _result(_run([_target(1, changes={"phones": _phones(**changes)})]))
    assert not result.contacts and not result.candidates


@pytest.mark.parametrize("kind", ["org_main", "work_direct", "unclassified"])
def test_other_numbers_do_not_count_as_mobiles(kind):
    result = _result(_run([_target(1, changes={"phones": _phones(type=kind)})]))
    assert not result.contacts and result.candidates[0].needs_phone


def test_cutoff_and_current_dates_both_apply():
    fresh = NOW.date() - timedelta(days=90)
    run = _run([_target(1, changes={"phones": _phones(observed_at=fresh.isoformat())})])
    assert len(_result(run).contacts) == 1
    assert not _result(run, today=NOW.date() + timedelta(days=1)).contacts


@pytest.mark.parametrize(
    "field,value",
    [
        ("role", "Deputy Director"),
        ("organization", "Example Supplier"),
        ("name", "Alex Example2"),
        ("email", "different@example.mil"),
        ("phone", "+12025550199"),
    ],
)
def test_relabeling_a_verified_person_is_rejected(field, value):
    target = _target(1).model_copy(update={field: value})
    result = _result(_run([target]))
    assert not result.contacts and not result.candidates


@pytest.mark.parametrize("i", [0, 1])
def test_modified_source_bytes_do_not_authorize_a_contact(i):
    target = _target(1)
    refs = list(target.evidence)
    refs[i] = refs[i].model_copy(update={"excerpt": refs[i].excerpt + " "})
    result = _result(_run([target.model_copy(update={"evidence": tuple(refs)})]))
    assert not result.contacts and not result.candidates


def test_duplicate_rows_count_once():
    one = _target(1)
    two = _target(2, phone=False)
    result = _result(_run([one, two, one, two]))
    assert len(result.contacts) == 1 and len(result.candidates) == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"name": "Alex Example1"},
        {"email": "ALEX1@example.mil"},
        {"contact_id": "person-1"},
        {"phones": _phones(2, number="(202) 555-0101")},
    ],
)
def test_conflicting_person_or_channel_holds_both_records(changes):
    result = _result(_run([_target(1), _target(2, changes=changes)]))
    assert not result.contacts and not result.candidates


def test_negative_record_cannot_be_replaced_by_duplicate():
    bad = _target(1, changes={"phones": _phones(dnc_status_cd="found")})
    result = _result(_run([bad, _target(1)]))
    assert not result.contacts and not result.candidates


def test_live_notices_do_not_inherit_unrelated_people():
    from tests.test_leadgen_from_assess import _run as live

    run = live()
    (d,) = decisions(run, today=run.as_of.date())
    result = coverage(run, today=run.as_of.date(), decision_id=d.id)
    assert not result.ready and not result.contacts and not result.candidates


def test_suppressed_phone_cannot_reappear_under_a_different_provider_id():
    bad = _target(2, changes={"phones": _phones(1, dnc_status_cd="listed")})
    assert bad.phone is None
    result = _result(_run([_target(1), bad]))
    assert not result.contacts and not result.candidates


def test_explicit_subject_id_is_a_valid_join_even_without_source_record_id():
    subject = contact_run(0).research.items[0]
    t = _target(1, changes={"join_record_ids": [subject.subject_id]})
    result = _result(_run([t]))
    assert result.contacts[0].join_ids == (subject.subject_id,)


def test_flagged_missing_email_is_the_only_eligible_screen_exception():
    warning = {"state": "accepted_with_flags", "findings": [{"rule_id": "S8"}]}
    t = _target(1, email=False, changes={"screen": warning})
    result = _result(_run([t]))
    assert len(result.candidates) == 1 and result.candidates[0].needs_email
    assert not result.candidates[0].needs_phone
