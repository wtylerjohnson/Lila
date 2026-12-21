"""Offline regression for paid identity, batching and phone result boundaries."""

from copy import deepcopy

import pytest

from tools import apollo_credits as credits
from tools import apollo_targets as apollo


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(apollo, "_http_post", forbidden)
    monkeypatch.setenv(credits.CREDIT_CAP_ENV, "500")


def forbidden(*args, **kwargs):
    pytest.fail("An unapproved request escaped preflight")


def matched(payload):
    return {
        "matches": [
            {"id": item["id"], "email": item["id"] + "@example.org"}
            for item in reversed(payload["details"])
        ]
    }


def contact(index):
    return {
        "contact_id": f"p{index}",
        "name": f"Person {index}",
        "organization": "Example Agency",
        "spec_id": "s1",
        "join_record_ids": ["case1"],
    }


def test_exact_id_billed_once_across_batches_and_joins_preserved(monkeypatch):
    rows = [contact(i) for i in range(11)]
    rows.append(dict(contact(0), spec_id="s2", join_record_ids=["case2"]))
    original = deepcopy(rows)
    sent = []

    def matcher(payload):
        sent.append(payload)
        return matched(payload)

    monkeypatch.setenv(credits.CREDIT_CAP_ENV, "11")
    record = credits.SpendRecord(calls_made=3)
    out = apollo.enrich(
        rows, key="fixture", matcher=matcher, spend=record, balance_before=11
    )
    assert rows == original
    assert len(sent) == out["calls"] == 2
    assert record.calls_made == 5
    assert out["estimate"].projected_total == out["matched"] == 11
    assert [item["id"] for batch in sent for item in batch["details"]] == [
        f"p{i}" for i in range(11)
    ]
    assert len(out["rows"]) == len(rows)
    for before, after in zip(rows, out["rows"], strict=True):
        assert after["spec_id"] == before["spec_id"]
        assert after["join_record_ids"] == before["join_record_ids"]
        assert after["email"] == before["contact_id"] + "@example.org"


@pytest.mark.parametrize(
    "conflict",
    [
        {"name": "Different Person"},
        {"organization": "Other Agency"},
        {"screen": {"state": "rejected"}},
        {"screen": {"verdict": "reject"}},
        {"role_conflict": True},
        {"excluded_reason": "Different office"},
    ],
)
def test_ambiguous_and_rejected_ids_cannot_be_bought(conflict):
    rows = [contact(1), dict(contact(1), **conflict), contact(2)]
    out = apollo.enrich(rows, key="fixture", matcher=matched)
    assert out["estimate"].people == 1
    assert [r["contact_id"] for r in out["rows"]] == ["p2"]
    assert [r["contact_id"] for r in out["screened_out"]] == ["p1", "p1"]


def test_invalid_ids_never_reach_a_billable_request():
    out = apollo.enrich(
        [{"contact_id": raw} for raw in (None, True, [], {}, " ", "x y")],
        key="fixture",
        matcher=forbidden,
    )
    assert out["calls"] == 0 and len(out["screened_out"]) == 6


@pytest.mark.parametrize(
    "reply",
    [
        [{"id": "p10"}],
        [{"id": "p1"}, {"id": "p1"}],
        [{"id": "p1", "name": "Different Person"}],
        [{"id": "p1", "organization": {"name": "Other Agency"}}],
        [42],
    ],
)
def test_conflicting_response_refuses_before_next_batch(reply):
    calls = []

    def answer(payload):
        calls.append(payload)
        return {"matches": reply}

    with pytest.raises(apollo.ApolloError):
        apollo.enrich([contact(i) for i in range(11)], key="fixture", matcher=answer)
    assert len(calls) == 1


def test_same_titles_different_search_constraints_stay_separate(monkeypatch):
    monkeypatch.setenv("LILA_ENABLE_APOLLO", "1")
    base = {"target_org": {"name": "Example Agency"}, "person_titles": ["Director"]}
    specs = [
        dict(base, spec_id="one"),
        dict(base, spec_id="two", person_seniorities=["director"]),
        dict(base, spec_id="three", person_locations=["Denver"]),
        dict(base, spec_id="four"),
    ]
    plan = apollo.dry_run(specs)
    sent = []
    result = apollo.resolve(
        specs, key="fixture", poster=lambda p: sent.append(p) or {"people": []}
    )
    assert sent == plan["searches"]
    assert len(sent) == result["receipt"]["calls_made"] == 3


@pytest.mark.parametrize("raw", [True, -1, "unknown", None])
def test_invalid_balance_refuses_default_rest_match(raw):
    balance = apollo.read_balance(
        "fixture", getter=lambda: {"num_credits_remaining": raw}
    )
    assert balance is None
    with pytest.raises(credits.CreditRefusal, match="balance unavailable"):
        apollo.enrich([contact(1)], key="fixture", balance_before=balance)


@pytest.mark.parametrize(
    "reply", [False, None, {}, {"ok": False}, {"error": "403", "ok": True}]
)
def test_silent_or_denied_probe_is_not_permission(reply):
    proof = credits.RetrievalProof()
    assert proof.prove(apollo.WEBHOOK_RESULT_PATH, lambda: reply) is False
    with pytest.raises(credits.RetrievalUnproven):
        proof.require(apollo.WEBHOOK_RESULT_PATH)


@pytest.fixture
def phone(monkeypatch):
    monkeypatch.setenv(apollo.PHONE_REVEAL_ENV, "on")
    proof = credits.RetrievalProof()
    assert proof.prove(apollo.WEBHOOK_RESULT_PATH, lambda: {"ok": True})
    return {
        "reveal_phone_number": True,
        "proof": proof,
        "balance_before": 100,
        "key": "fixture",
    }


def test_proof_alone_cannot_trigger_an_uncollectable_reveal(phone):
    with pytest.raises(credits.RetrievalUnproven, match="consumer"):
        apollo.enrich([contact(1)], matcher=forbidden, **phone)
    with pytest.raises(credits.RetrievalUnproven, match="consumer"):
        apollo.enrich([contact(1)], phone_consumer=forbidden, **phone)


def test_cap_applies_to_both_match_and_phone_before_request(phone, monkeypatch):
    monkeypatch.setenv(credits.CREDIT_CAP_ENV, "17")
    with pytest.raises(credits.CreditRefusal, match="projected spend 18"):
        apollo.enrich(
            [contact(1), contact(2)],
            matcher=forbidden,
            phone_consumer=forbidden,
            **phone,
        )


def test_async_result_must_return_for_this_request(phone):
    with pytest.raises(apollo.ApolloError, match="different request"):
        apollo.enrich(
            [contact(1)],
            matcher=lambda p: {"request_id": "a"},
            phone_consumer=lambda request_id: {"request_id": "b", "matches": []},
            **phone,
        )


def test_paired_offline_adapter_consumes_the_exact_result_once(phone):
    def matcher(payload):
        assert payload == {"details": [{"id": "p1"}], "reveal_phone_number": True}
        return {"request_id": "correlated"}

    def consume(request_id):
        assert request_id == "correlated"
        return {
            "request_id": request_id,
            "matches": [
                {
                    "id": "p1",
                    "mobile_phone": [
                        {
                            "sanitized_number": "+12025550121",
                            "status_cd": "valid_number",
                        }
                    ],
                }
            ],
        }

    out = apollo.enrich(
        [contact(1), contact(1)], matcher=matcher, phone_consumer=consume, **phone
    )
    assert out["calls"] == 1 and out["estimate"].projected_total == 9
    assert out["rows"][0]["phones"][0]["number"] == "+12025550121"


def test_only_exact_returned_roles_are_paid_with_each_verified_join(monkeypatch):
    monkeypatch.setenv("LILA_ENABLE_APOLLO", "1")
    base = {
        "target_org": {"name": "Example Agency", "kind": "buying_component"},
        "person_titles": ["Program Manager"],
        "seeks_tiers": [1],
        "persona_titles": {"1": ["Program Manager"]},
    }
    specs = [
        dict(base, spec_id="one", join_record_ids=["record1"]),
        dict(
            base,
            spec_id="two",
            join_record_ids=["record2"],
            person_locations=["Denver"],
        ),
    ]
    good = {
        "name": "Dana Example",
        "organization": {"name": "EXAMPLE Agency"},
        "title": "Program   Manager",
    }

    def search(payload):
        return {
            "people": [
                dict(good, id="a"),
                dict(good, id="b", organization={}),
                dict(good, id="c", organization={"name": "Other Employer"}),
                dict(good, id="d", title="Former Program Manager"),
            ]
        }

    requests = []

    def matcher(payload):
        requests.append(payload)
        return matched(payload)

    balances = iter([100, 99])
    out = apollo.resolve(
        specs,
        key="fixture",
        poster=search,
        matcher=matcher,
        balance_getter=lambda: {"num_credits_remaining": next(balances)},
        enrich_emails=True,
    )
    assert requests == [{"details": [{"id": "a"}], "reveal_phone_number": False}]
    assert [r["join_record_ids"] for r in out["contacts"]] == [["record1"], ["record2"]]
    assert len(out["receipt"]["screened_out"]) == 6
    assert out["receipt"]["spend"]["calls_made"] == 3
    assert out["receipt"]["spend"]["credits_projected"] == 1
    assert out["receipt"]["spend"]["credits_spent"] == 1


@pytest.fixture
def scoped_spec(monkeypatch):
    monkeypatch.setenv("LILA_ENABLE_APOLLO", "1")
    return {
        "spec_id": "motion-1",
        "target_org": {
            "name": "Example Agency",
            "domain": "Example.GOV",
            "kind": "buying_component",
        },
        "join_record_ids": ["record1"],
        "person_titles": ["Program Manager"],
        "seeks_tiers": [1],
        "persona_titles": {"1": ["Program Manager"]},
    }


@pytest.mark.parametrize(
    "scope",
    [
        {},
        {"domain": "example"},
        {"domain": "www.example.gov"},
        {"domain": "https://example.gov"},
        {"domain": "abc@example.gov"},
        {"apollo_id": "too-short"},
        {"apollo_id": "g" * 24},
        {"apollo_id": "a" * 24, "domain": "*"},
    ],
)
def test_no_rest_request_if_any_search_is_unscoped(scoped_spec, scope):
    bad = dict(scoped_spec, spec_id="bad", target_org={"name": "Second", **scope})
    specs = [scoped_spec, bad]
    assert len(apollo.dry_run(specs)["rest_holds"]) == 1
    with pytest.raises(apollo.ApolloError):
        apollo.resolve(specs, key="fixture")


def masked_hit(**overrides):
    return {
        "id": "p1",
        "first_name": "Dana",
        "last_name_obfuscated": "Re***s",
        "organization": {"name": "Example Agency"},
        "title": "Program Manager",
        **overrides,
    }


@pytest.mark.parametrize("by_id", [True, False])
def test_live_wire_uses_current_filters_and_no_name_only_search(
    monkeypatch, scoped_spec, by_id
):
    if by_id:
        del scoped_spec["target_org"]["domain"]
        scoped_spec["target_org"]["apollo_id"] = "A" * 24
    scoped_spec["person_locations"] = ["Denver"]
    seen = []

    def post(url, payload, key):
        seen.append(url)
        assert url == "https://api.apollo.io/api/v1/mixed_people/api_search"
        assert payload == {
            "include_similar_titles": False,
            "person_titles": ["Program Manager"],
            "page": 1,
            "per_page": 10,
            "person_locations": ["Denver"],
            **(
                {"organization_ids": ["a" * 24]}
                if by_id
                else {"q_organization_domains_list": ["example.gov"]}
            ),
        }
        return {"people": [masked_hit()]}

    monkeypatch.setattr(apollo, "_http_post", post)
    out = apollo.resolve([scoped_spec], key="fixture")
    assert len(seen) == 1
    assert out["contacts"] == []
    assert len(out["receipt"]["screened_out"]) == 1


def test_masked_name_released_only_after_exact_enrichment(monkeypatch, scoped_spec):
    scoped_spec["target_org"]["apollo_id"] = "a" * 24
    calls = []

    def post(url, payload, key):
        calls.append(url)
        if url == apollo.API_URL:
            return {
                "people": [
                    masked_hit(),
                    masked_hit(id="p2", organization={"name": "Former Agency"}),
                    masked_hit(
                        id="p3",
                        organization={"name": "Example Agency", "domain": "other.gov"},
                    ),
                    masked_hit(id="p4", title="Deputy Program Manager"),
                    masked_hit(id="p5", last_name_obfuscated="***"),
                    masked_hit(id="p6", last_name_obfuscated=None),
                    masked_hit(id="p7", has_email=False),
                    masked_hit(id="p8", organization_id="b" * 24),
                ]
            }
        if url == apollo.PROFILE_URL:
            return {"num_credits_remaining": 100}
        assert url == apollo.BULK_MATCH_URL
        assert payload == {"details": [{"id": "p1"}], "reveal_phone_number": False}
        return {
            "matches": [
                {
                    "id": "p1",
                    "first_name": "Dana",
                    "last_name": "Reyes",
                    "title": "Program Manager",
                    "organization": {
                        "name": "Example Agency",
                        "primary_domain": "example.gov",
                    },
                    "email": "dana.reyes@example.gov",
                }
            ]
        }

    monkeypatch.setattr(apollo, "_http_post", post)
    out = apollo.resolve([scoped_spec], key="fixture", enrich_emails=True)
    (row,) = out["contacts"]
    assert row["name"] == "Dana Reyes"
    assert "_surname_mask" not in row
    assert row["provenance"]["source"] == apollo.ENRICH_SOURCE_NAME
    assert row["join_record_ids"] == ["record1"]
    assert calls == [
        apollo.API_URL,
        apollo.PROFILE_URL,
        apollo.BULK_MATCH_URL,
        apollo.PROFILE_URL,
    ]


@pytest.mark.parametrize(
    "reply",
    [
        None,
        {"id": "p1"},
        {"id": "p1", "name": "Dana Reyes"},
    ],
)
def test_no_partial_contact_if_match_lacks_name_or_role(scoped_spec, reply):
    out = apollo.resolve(
        [scoped_spec],
        key="fixture",
        enrich_emails=True,
        poster=lambda p: {"people": [masked_hit()]},
        matcher=lambda p: {"matches": [reply]},
        balance_getter=lambda: {"num_credits_remaining": 100},
    )
    assert out["contacts"] == []
    assert out["receipt"]["screened_out"][0]["contact_id"] == "p1"


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": "Other Reyes"},
        {"name": "Dana Fisher"},
        {"name": "Dana Re***s"},
        {"first_name": "Dana", "last_name": "Other"},
        {"organization": {"name": "Example Agency", "primary_domain": "another.gov"}},
    ],
)
def test_conflicting_mask_or_current_employer_refuses_contact(scoped_spec, overrides):
    match = {
        "id": "p1",
        "name": "Dana Reyes",
        "title": "Program Manager",
        "organization": {"name": "Example Agency"},
        **overrides,
    }
    with pytest.raises(apollo.ApolloError):
        apollo.resolve(
            [scoped_spec],
            key="fixture",
            enrich_emails=True,
            poster=lambda p: {"people": [masked_hit()]},
            matcher=lambda p: {"matches": [match]},
            balance_getter=lambda: {"num_credits_remaining": 100},
        )
