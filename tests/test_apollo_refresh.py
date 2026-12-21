"""Exercise the CLI spend boundary with a temporary approved scope and fake HTTP."""

import fcntl
from argparse import Namespace

import pytest

import run_targets as runner
from agents.golden_press import targets_store
from tests.test_target_approval_check import CLIENT, SLUG, authorize, saved, spec
from tools import apollo_targets as provider
from tools.target_approval_check import title_requests


@pytest.fixture
def scope(tmp_path, monkeypatch):
    monkeypatch.setenv(targets_store.STORE_DIR_ENV, str(tmp_path))
    monkeypatch.setenv("LILA_REVIEW_DIR", str(tmp_path))
    monkeypatch.setenv("LILA_ENABLE_APOLLO", "on")
    monkeypatch.setattr(runner, "_ROOT", tmp_path)
    monkeypatch.setattr("agents.review.target_gate_status", lambda *a, **k: (True, []))
    monkeypatch.setattr(provider, "api_key", lambda: "fixture")
    monkeypatch.setattr(
        provider, "_http_post", lambda *a: pytest.fail("unexpected request")
    )
    specs = [spec()]
    specs[0]["target_org"]["domain"] = "example.org"
    pack = saved(tmp_path, specs)
    (request,) = title_requests(CLIENT, specs, pack)
    authorize(tmp_path, request)
    args = Namespace(
        client=CLIENT, cap=3, per_account=5, no_enrich=False, state_root=None
    )
    return args, SLUG, specs, pack


def test_overlapping_refresh_stops_before_discovery(scope):
    path = targets_store.store_path(SLUG).with_suffix(".supply.lock")
    with path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(provider.ApolloError, match="already running"):
            runner._supply(*scope)


def test_corrupt_store_cannot_trigger_a_second_purchase(scope):
    path = targets_store.store_path(SLUG)
    path.write_text("{")
    with pytest.raises(provider.ApolloError, match="need review"):
        runner._supply(*scope)
    assert path.read_text() == "{"


@pytest.mark.parametrize("mode", ["empty", "no_enrich", "truncated"])
def test_incomplete_replacement_never_discards_a_saved_contact(
    scope, monkeypatch, mode
):
    prior = {"contacts": [{"contact_id": "keep"}], "receipt": {}}
    targets_store.write(SLUG, prior)
    scope[0].no_enrich = mode == "no_enrich"

    def partial(*a, previous, **kw):
        assert previous == prior
        return {
            "contacts": [] if mode == "empty" else [{"contact_id": "partial"}],
            "receipt": {"truncated": mode == "truncated"},
        }

    monkeypatch.setattr(provider, "resolve", partial)
    assert runner._supply(*scope) == 2
    assert targets_store.load(SLUG) == prior


def test_approval_drift_after_discovery_stops_before_match(
    scope, monkeypatch, tmp_path
):
    calls = []

    def post(url, *a, **kw):
        calls.append(url)
        if url == provider.API_URL:
            return {
                "people": [
                    {
                        "id": "one",
                        "name": "Example Person",
                        "title": "Program Lead",
                        "organization": {"name": "Example Agency"},
                    }
                ]
            }
        if url == provider.PROFILE_URL:
            saved(tmp_path, [spec(title="Changed")])
            return {"num_credits_remaining": 20}
        pytest.fail("paid match after the targeting scope changed")

    monkeypatch.setattr(provider, "_http_post", post)
    with pytest.raises(provider.ApolloError, match="scope changed"):
        runner._supply(*scope)
    assert calls == [provider.API_URL, provider.PROFILE_URL]
    assert targets_store.load(SLUG) is None
