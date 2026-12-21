"""Offline boundaries for reusing saved Apollo work emails."""

from copy import deepcopy
from datetime import UTC, date, timedelta

import pytest

from tools.apollo_reuse import split_cached

TODAY = date(2026, 12, 21)


def _proof(age):
    return {
        "class": "apollo",
        "source": "apollo.mixed_people_search",
        "retrieved_at": (TODAY - timedelta(days=age)).isoformat(),
    }


def _search(**changes):
    return {
        "contact_id": "apollo-1",
        "spec_id": "one",
        "spec_ids": ["one", "two"],
        "join_record_ids": ["case1", "case2"],
        "name": "Dana Example",
        "organization": "Example Agency",
        "title": "Program Manager",
        "provenance": _proof(0),
        "screen": {"state": "accepted_with_flags", "findings": [{"rule_id": "S7"}]},
        **changes,
    }


def _stored(**changes):
    saved = _search(
        email="dana@example.gov",
        email_status="verified",
        enriched=True,
        screen={"state": "accepted", "verdict": "pass", "findings": []},
        provenance=_proof(90),
        phones=[
            {
                "number": "+12025550121",
                "type": "mobile",
                "dnc_status_cd": "not_found",
                "status_cd": "valid_number",
                "observed_at": _proof(90)["retrieved_at"],
            }
        ],
    )
    return {**saved, **changes}


def _payload(*rows):
    return {"receipt": {"retrieved_at": TODAY.isoformat()}, "contacts": list(rows)}


def test_partition_keeps_only_current_search_and_original_evidence():
    saved = _stored()
    previous = _payload(saved, _stored(contact_id="old", do_not_call=True))
    new = _search(contact_id="new")
    rows = [
        _search(
            name="Dana",
            _surname_mask="Ex***e",
            title="PROGRAM  Manager",
            join_record_ids=["case2", "case1"],
        ),
        new,
    ]
    before = deepcopy((rows, previous))
    assert split_cached(rows, previous, today=TODAY) == ([new], [saved])
    assert (rows, previous) == before
    assert split_cached(rows, None, today=TODAY) == (rows, [])
    assert split_cached([], previous, today=TODAY) == ([], [])


@pytest.mark.parametrize(
    "changes",
    [
        {"provenance": _proof(91)},
        {"provenance": _proof(-1)},
        {"provenance": {"class": "apollo", "retrieved_at": "2026-13-01"}},
        {"provenance": dict(_proof(1), **{"class": "operator"})},
        {"field_provenance": {"email": _proof(91)}},
        {"field_provenance": {"email": dict(_proof(0), **{"class": "operator"})}},
        {"email_locked": True},
        {"email_status": "unverified"},
        {"email": "email_not_unlocked@domain.com"},
        {"email": "dana@gmail.com"},
        {"email": "info@example.gov"},
        {"email": "dana@@example.gov"},
        {"screen": {"state": "accepted_with_flags"}},
        {"screen": {}},
        {"organization": ""},
        {"title": None},
        {"name": ""},
        {"contact_id": "APOLLO-1"},
        {"spec_id": "two"},
        {"spec_ids": ["one"]},
        {"join_record_ids": ["case1"]},
        {"join_record_ids": []},
    ],
)
def test_miss_requires_refresh_without_rolling_dates_forward(changes):
    rows = [_search()]
    assert split_cached(rows, _payload(_stored(**changes)), today=TODAY) == (rows, [])


@pytest.mark.parametrize(
    "changes",
    [
        {"name": "Dana Examples"},
        {"organization": "Other"},
        {"title": "Deputy Program Manager"},
        {"excluded_reason": "wrong office"},
        {"role_conflict": True},
        {"screen": {"state": "rejected"}},
        {"screen": {"verdict": "reject"}},
        {"email_domain_catchall": True},
        {"email_status": "invalid"},
        {"phones": [{"dnc_status_cd": "found"}]},
        {"phones": [{"dnc_status_cd": "listed"}]},
        {"phones": [{"status_cd": "invalid"}]},
        {"do_not_contact": True},
        {"email": "other@example.gov"},
    ],
)
def test_conflict_or_suppression_blocks_spend_even_with_one_good_match(changes):
    with pytest.raises(ValueError):
        split_cached([_search()], _payload(_stored(), _stored(**changes)), today=TODAY)


@pytest.mark.parametrize(
    "row",
    [
        _search(name="Dan", _surname_mask="Ex***e"),
        _search(name="Dana", _surname_mask="Ex***y"),
        _search(name="Dana", _surname_mask="Ed***e"),
        _search(name="Dana"),
        _search(email="other@example.gov"),
        _search(unsubscribed=True),
    ],
)
def test_search_conflicts_block_spend(row):
    with pytest.raises(ValueError):
        split_cached([row], _payload(_stored()), today=TODAY)


def test_prior_exclusion_blocks_new_attempt():
    previous = _payload()
    previous["receipt"]["screened_out"] = [{"contact_id": "apollo-1"}]
    with pytest.raises(ValueError):
        split_cached([_search()], previous, today=TODAY)


def test_disputed_email_on_a_different_join_is_still_a_conflict():
    other = _stored(
        join_record_ids=["other"], email="other@example.gov", provenance=_proof(91)
    )
    with pytest.raises(ValueError):
        split_cached([_search()], _payload(_stored(), other), today=TODAY)


def test_one_person_can_serve_multiple_distinct_scopes():
    change = {"join_record_ids": ["other"]}
    saved = _stored()
    previous = _payload(saved, _stored(**change))
    row = _search(join_record_ids=["third"])
    assert split_cached([_search(), row], previous, today=TODAY) == ([row], [saved])


def test_resolve_reuses_verified_match_without_balance_or_paid_call(monkeypatch):
    from datetime import datetime

    from tools import apollo_targets

    def forbidden(*args, **kwargs):
        pytest.fail("A saved match must skip the balance and paid request")

    monkeypatch.setenv("LILA_ENABLE_APOLLO", "1")
    monkeypatch.setattr(apollo_targets, "_http_post", forbidden)
    monkeypatch.setattr(apollo_targets, "read_balance", forbidden)
    spec = {
        "spec_id": "one",
        "join_record_ids": ["case1", "case2"],
        "target_org": {"name": "Example Agency", "kind": "buying_component"},
        "person_titles": ["Program Manager"],
        "seeks_tiers": [1],
        "persona_titles": {"1": ["Program Manager"]},
    }
    person = {
        "id": "apollo-1",
        "first_name": "Dana",
        "last_name_obfuscated": "Ex***e",
        "title": "Program Manager",
        "organization": {"name": "Example Agency"},
    }
    saved = _stored(spec_ids=["one"])
    options = {
        "key": "fixture",
        "now": datetime(2026, 12, 21, tzinfo=UTC),
        "poster": lambda _: {"people": [person]},
        "matcher": forbidden,
        "enrich_emails": True,
    }
    result = apollo_targets.resolve([spec], previous=_payload(saved), **options)
    assert result["contacts"] == [saved]
    assert result["receipt"]["enrich_calls"] == 0
    assert result["receipt"]["contacts_reused"] == 1
    assert result["receipt"]["calls_made"] == 1

    suppressed = dict(saved, phones=[{"dnc_status_cd": "listed"}])
    with pytest.raises(apollo_targets.ApolloError, match="review"):
        apollo_targets.resolve([spec], previous=_payload(suppressed), **options)
