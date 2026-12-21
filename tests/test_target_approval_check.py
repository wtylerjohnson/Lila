"""An exact search vocabulary is required before a targeting supply run."""

from __future__ import annotations

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from agents.golden_press import title_approval
from agents.golden_press.records import EvidencePack, GoldenRecord
from tools import target_approval_check as gates

CLIENT = "Example Networks"
SLUG = "example_networks"


def spec(sid="first", org="Example Agency", rid="Case-1", title="Program Lead"):
    return {
        "spec_id": sid,
        "target_org": {"kind": "buying_component", "name": org},
        "buying_component": org,
        "row_class": "displacement",
        "person_titles": [title],
        "person_locations": ["United States"],
        "person_seniorities": ["director"],
        "join_record_ids": [rid],
        "join_records": [{"record_id": rid}],
    }


def saved(tmp_path, specs):
    pack = EvidencePack(
        client_name=CLIENT,
        generated_at="2026-12-21T12:00:00Z",
        records=[
            GoldenRecord(record_id=rid, lane="L2_entity_award", title="Gateway service")
            for rid in ["Case-1", "Case-2"]
        ],
        research={"terms": ["gateway"]},
        targeting={"specs": specs},
    )
    path = gates.pack_path(SLUG, tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(pack.model_dump_json())
    return pack


def authorize(root: Path, request: gates.TitleRequest, **updates):
    return title_approval.record_title_approval(
        CLIENT,
        review_dir=str(root),
        motion_id=request.motion_id,
        fingerprint=updates.get("fingerprint", request.fingerprint),
        titles=updates.get("titles", request.titles),
        approved_at="2026-12-21T13:00:00Z",
    )


def roles(root):
    return gates.approved_roles(CLIENT, root=root, review_dir=str(root))


@pytest.fixture
def unlocked(tmp_path, monkeypatch):
    monkeypatch.setattr("agents.review.target_gate_status", lambda *a, **k: (True, []))
    monkeypatch.setenv("LILA_REVIEW_DIR", str(tmp_path))
    return tmp_path


def test_exact_record_and_employer_pairs_and_repeated_searches(unlocked):
    specs = [
        spec(),
        spec("second", "Second Agency", "Case-2", "Agency Director"),
    ]
    pack = saved(unlocked, specs)
    (request,) = gates.title_requests(CLIENT, specs, pack)
    assert not roles(unlocked)
    path = authorize(unlocked, request)
    receipt = path.read_bytes()
    assert roles(unlocked) == {
        gates.role_key("Case-1", " example  AGENCY ", "Program LEAD"),
        gates.role_key("Case-2", "Second Agency", "Agency Director"),
    }
    assert path.read_bytes() == receipt
    assert not gates.role_key("case-1", "Example Agency", "Program Lead") in roles(
        unlocked
    )
    assert gates.title_requests(CLIENT, list(reversed(specs)), pack) == [request]
    # R1 and R2 can legitimately repeat a spec ID for the same query.
    repeated = [spec(), spec(rid="Case-2")]
    second = saved(unlocked, repeated)
    (request,) = gates.title_requests(CLIENT, repeated, second)
    authorize(unlocked, request)
    assert {rid for rid, _, _ in roles(unlocked)} == {"Case-1", "Case-2"}
    repeated[1]["person_titles"] = ["Director"]
    saved(unlocked, repeated)
    assert not roles(unlocked)


@pytest.mark.parametrize(
    "drift",
    [
        "pack",
        "wrong_client",
        "title",
        "role_swap",
        "record",
        "filter",
        "bound",
        "wrong_organization",
        "capability",
        "duplicate",
        "unjoined",
        "revoked",
        "invalid",
        "missing",
        "other_owner",
        "fingerprint",
        "target",
    ],
)
def test_drift_or_incomplete_proof_never_supplies_a_role(unlocked, monkeypatch, drift):
    pack = saved(
        unlocked, [spec(), spec("other", "Second Agency", "Case-2", "Director")]
    )
    specs = pack.targeting["specs"]
    (request,) = gates.title_requests(CLIENT, specs, pack)
    path = authorize(unlocked, request)
    assert roles(unlocked)
    if drift == "pack":
        pack.client_name = "EXAMPLE NETWORKS"
    elif drift == "wrong_client":
        data = json.loads(path.read_text())
        data["client"] = "Other Client"
        path.write_text(json.dumps(data))
    elif drift == "title":
        authorize(unlocked, request, titles=["Other Title"])
    elif drift == "role_swap":
        # Same union of titles, IDs and organizations, different binding.
        specs[0]["person_titles"], specs[1]["person_titles"] = (
            specs[1]["person_titles"],
            specs[0]["person_titles"],
        )
    elif drift == "record":
        pack.records[0].title = "Unrelated"
    elif drift == "filter":
        specs[0]["person_locations"] = ["Other"]
    elif drift == "bound":
        specs[1]["person_seniorities"] = []
    elif drift == "wrong_organization":
        specs[0]["target_org"]["name"] = "Other"
    elif drift == "capability":
        pack.research["terms"].append("unrelated")
    elif drift == "duplicate":
        pack.records.append(deepcopy(pack.records[0]))
    elif drift == "unjoined":
        specs[0]["join_record_ids"] = ["missing"]
    elif drift == "revoked":
        title_approval.revoke_title_approval(
            CLIENT,
            motion_id=request.motion_id,
            revoked_at="2026-12-21T14:00:00Z",
            review_dir=str(unlocked),
        )
    elif drift == "invalid":
        path.write_text('{"motions": ["broken"]}')
    elif drift == "missing":
        path.unlink()
    elif drift == "other_owner":
        specs[1]["join_records"][0]["record_id"] = "Case-1"
    elif drift == "fingerprint":
        authorize(unlocked, request, fingerprint="")
    elif drift == "target":
        monkeypatch.setattr(
            "agents.review.target_gate_status", lambda *a, **k: (False, ["held"])
        )
    gates.pack_path(SLUG, unlocked).write_text(pack.model_dump_json())
    assert not roles(unlocked)


def test_missing_pack_or_malformed_stored_specs_hold(unlocked):
    assert not roles(unlocked)
    saved(unlocked, [{"spec_id": "first"}])
    assert not roles(unlocked)
    gates.pack_path(SLUG, unlocked).write_text("{")
    assert not roles(unlocked)


@pytest.mark.parametrize("search_only", [False, True])
def test_one_missing_motion_stops_the_whole_supply_run(
    unlocked, monkeypatch, capsys, search_only
):
    import run_targets

    specs = [spec(), {**spec("second", rid="Case-2"), "row_class": "renewal"}]
    pack = saved(unlocked, specs)
    first, _second = gates.title_requests(CLIENT, specs, pack)
    authorize(unlocked, first)
    assert roles(unlocked) == first.roles
    monkeypatch.setattr(run_targets, "_ROOT", unlocked)
    monkeypatch.setenv("LILA_ENABLE_APOLLO", "on")
    monkeypatch.setenv("APOLLO_API_KEY", "synthetic-test-value")
    args = ["run_targets.py", "--client", CLIENT]
    if search_only:
        args.append("--no-enrich")
    monkeypatch.setattr(sys, "argv", args)
    monkeypatch.setattr(
        run_targets.apollo_targets,
        "resolve",
        lambda *a, **k: pytest.fail("Unexpected supply call"),
    )
    assert run_targets.main() == 2
    assert "Title approval blocked" in capsys.readouterr().err


def test_dry_run_exports_the_exact_motion_without_reading_or_writing_approvals(
    tmp_path, monkeypatch, capsys
):
    import run_targets

    pack = saved(tmp_path, [spec()])
    (request,) = gates.title_requests(CLIENT, pack.targeting["specs"], pack)
    monkeypatch.setattr(run_targets, "_ROOT", tmp_path)
    monkeypatch.setattr(
        sys, "argv", ["run_targets.py", "--client", CLIENT, "--dry-run"]
    )
    monkeypatch.setattr(
        "agents.review.target_gate_status",
        lambda *a, **k: pytest.fail("Dry run touched the gate"),
    )
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert run_targets.main() == 0
    out = capsys.readouterr().out
    assert request.motion_id in out and request.fingerprint in out
    assert "Program Lead" in out and "Case-1" in out
    assert "DRY RUN: HELD" in out and "rest_holds" in out
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before


@pytest.fixture
def approve_cli(tmp_path, monkeypatch, capsys):
    import run_targets

    root = tmp_path.resolve()
    directory = root / "data" / "review"
    directory.mkdir(parents=True)
    first = spec()
    first["target_org"].update(apollo_id="a" * 24, domain="example.com")
    pack = saved(root, [first])
    (req,) = gates.title_requests(CLIENT, pack.targeting["specs"], pack)
    monkeypatch.setattr(run_targets, "_ROOT", root)
    monkeypatch.setattr("agents.review.target_gate_status", lambda *a, **k: (True, []))
    monkeypatch.delenv("LILA_REVIEW_DIR", raising=False)
    monkeypatch.delenv("APOLLO_API_KEY", raising=False)
    monkeypatch.delenv("LILA_ENABLE_APOLLO", raising=False)
    monkeypatch.setattr(
        sys,
        "argv",
        ["run_targets.py", "--client", CLIENT, "--approve-titles", req.fingerprint],
    )

    def refuse(*a, **k):
        pytest.fail("An approval touched a provider, target store or unexpected prompt")

    monkeypatch.setattr("builtins.input", refuse)
    for attr in ("resolve", "api_key", "_http_post", "dry_run"):
        monkeypatch.setattr(run_targets.apollo_targets, attr, refuse)
    monkeypatch.setattr(run_targets.targets_store, "write", refuse)

    def execute(*, tty_in=True, tty_out=True):
        with monkeypatch.context() as m:
            m.setattr(sys.stdin, "isatty", lambda: tty_in)
            m.setattr(sys.stdout, "isatty", lambda: tty_out)
            return run_targets.main()

    return (
        execute,
        directory,
        req,
        title_approval.approval_path(CLIENT, str(directory)),
    )


def test_interactive_scope_only_and_unchanged_repeat_is_read_only(
    approve_cli, monkeypatch, capsys
):
    main, directory, req, path = approve_cli
    with monkeypatch.context() as m:
        m.setattr("builtins.input", lambda prompt: "APPROVE TITLES")
        assert main() == 0
    output = capsys.readouterr().out
    for word in (
        req.motion_id,
        req.fingerprint,
        "Case-1",
        "Example Agency",
        "Program Lead",
        "example.com",
        "a" * 24,
        "No credits are granted or spent",
    ):
        assert word in output
    data = json.loads(path.read_bytes())
    assert set(data["motions"]) == {req.motion_id}
    assert data["motions"][req.motion_id]["approved_at"]
    gates.require_approved(CLIENT, req, review_dir=str(directory))
    before = {f: f.read_bytes() for f in directory.rglob("*") if f.is_file()}
    assert all(p == path or ".history" in p.parts for p in before)
    assert main() == 0
    assert "already approved" in capsys.readouterr().out
    assert {f: f.read_bytes() for f in directory.rglob("*") if f.is_file()} == before


@pytest.mark.parametrize(
    "defect",
    [
        "noninteractive",
        "redirected",
        "wrong_hash",
        "short_hash",
        "target_held",
        "revoked_client",
        "revoked_motion",
        "wrong_titles",
        "malformed",
        "linked",
        "linked_history",
        "alternate_dir",
        "other_client",
        "cancelled",
        "interrupted",
    ],
)
def test_interactive_mode_holds_without_unrelated_writes(
    approve_cli, monkeypatch, defect
):
    main, directory, req, path = approve_cli
    if defect == "short_hash":
        sys.argv[-1] = req.fingerprint[:12]
    elif defect == "wrong_hash":
        sys.argv[-1] = "0" * 64
    elif defect == "target_held":
        monkeypatch.setattr(
            "agents.review.target_gate_status", lambda *a, **k: (False, ["held"])
        )
    elif defect in ("revoked_client", "revoked_motion"):
        authorize(directory, req)
        title_approval.revoke_title_approval(
            CLIENT,
            revoked_at="2026-12-21T15:33:00Z",
            review_dir=str(directory),
            motion_id=req.motion_id if defect == "revoked_motion" else "",
        )
    elif defect == "wrong_titles":
        authorize(directory, req, titles=["Another role"])
    elif defect == "malformed":
        path.write_text("{")
    elif defect == "linked":
        path.symlink_to(directory / "unrelated.json")
    elif defect == "linked_history":
        (directory / ".history").symlink_to(directory.parent)
    elif defect == "alternate_dir":
        monkeypatch.setenv("LILA_REVIEW_DIR", str(directory.parent))
    elif defect == "other_client":
        authorize(directory, req)
        data = json.loads(path.read_bytes())
        data["client"] = "Another client"
        path.write_text(json.dumps(data))
    elif defect == "cancelled":
        monkeypatch.setattr("builtins.input", lambda prompt: "YES")
    elif defect == "interrupted":

        def interrupt(prompt):
            raise EOFError

        monkeypatch.setattr("builtins.input", interrupt)
    before = {p: p.read_bytes() for p in directory.rglob("*") if p.is_file()}
    assert main(tty_in=defect != "noninteractive", tty_out=defect != "redirected") == 2
    assert before == {p: p.read_bytes() for p in directory.rglob("*") if p.is_file()}


@pytest.mark.parametrize(
    "change", ["target", "domain", "employer_id", "records", "title", "concurrent"]
)
def test_approval_rechecks_target_pack_and_prior_bytes_after_prompt(
    approve_cli, monkeypatch, change
):
    main, directory, req, path = approve_cli
    pack_path = gates.pack_path(SLUG, directory.parents[1])

    confirmed = []

    def confirm(prompt):
        confirmed.append(True)
        if change == "target":
            monkeypatch.setattr(
                "agents.review.target_gate_status", lambda *a, **k: (False, ["held"])
            )
        elif change == "concurrent":
            authorize(directory, req)
        else:
            pack = json.loads(pack_path.read_bytes())
            org = pack["targeting"]["specs"][0]["target_org"]
            if change == "domain":
                org["domain"] = "other.example"
            elif change == "employer_id":
                org["apollo_id"] = "b" * 24
            elif change == "records":
                pack["records"][0]["title"] = "New subject"
            elif change == "title":
                pack["targeting"]["specs"][0]["person_titles"] = ["New role"]
            pack_path.write_text(json.dumps(pack))
        return "APPROVE TITLES"

    monkeypatch.setattr("builtins.input", confirm)
    assert main() == 2
    assert confirmed == [True]
    if change == "concurrent":
        assert (
            json.loads(path.read_bytes())["motions"][req.motion_id]["approved_at"]
            == "2026-12-21T13:00:00Z"
        )
    else:
        assert not path.exists()


@pytest.mark.parametrize(
    "options",
    [
        ["--state-root", "/tmp"],
        ["--state-root="],
        ["--no-enrich"],
        ["--cap", "1"],
        ["--per-account", "1"],
        ["--dry-run"],
        ["--client", "Another"],
        ["--approve-titles", "a" * 64],
    ],
)
def test_approval_mode_rejects_ambiguous_arguments(approve_cli, options):
    main, _dir, _request, path = approve_cli
    sys.argv.extend(options)
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    assert not path.exists()


@pytest.mark.parametrize(
    "field,bad",
    [
        ("apollo_id", "x" * 24),
        ("apollo_id", 42),
        ("domain", "https://example.org"),
        ("domain", "example.org/"),
        ("domain", "example.org?x=1"),
        ("domain", ""),
        ("domain", "WwW.Example.Org"),
    ],
)
def test_invalid_employer_lookup_never_produces_a_title_request(tmp_path, field, bad):
    first = spec()
    first["target_org"][field] = bad
    pack = saved(tmp_path, [first])
    with pytest.raises(ValueError):
        gates.title_requests(CLIENT, [first], pack)


def test_employer_identifiers_match_search_normalization():
    assert gates.organization_scope(
        {"apollo_id": "A" * 24, "domain": "ExaMple.Co.Uk"}
    ) == ("a" * 24, "example.co.uk")
    assert gates.organization_scope({}) == (None, None)


def test_refresh_preserves_decisions_for_all_other_motions(approve_cli, monkeypatch):
    main, directory, request, path = approve_cli
    root = directory.parents[1]
    first_request = gates.load_specs(SLUG, root)[0][0]
    second_request = {**spec("second", rid="Case-2"), "row_class": "renewal"}
    specs = [first_request, second_request]
    pack = saved(root, specs)
    motions = gates.title_requests(CLIENT, specs, pack)
    assert request in motions
    other = next(r for r in motions if r != request)
    authorize(directory, request, fingerprint="0" * 64, titles=["Old title"])
    authorize(directory, other)
    before = json.loads(path.read_bytes())
    monkeypatch.setattr("builtins.input", lambda prompt: "APPROVE TITLES")
    assert main() == 0
    after = json.loads(path.read_bytes())
    assert before["motions"].pop(request.motion_id)["fingerprint"] == "0" * 64
    assert after["motions"].pop(request.motion_id)["fingerprint"] == request.fingerprint
    assert before == after
    for motion in motions:
        gates.require_approved(CLIENT, motion, review_dir=str(directory))
