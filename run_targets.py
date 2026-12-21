#!/usr/bin/env python3
"""Targeting supply step: resolve Band 09's specs into the targets store.

    python3 run_targets.py --client "NetScout" --dry-run
    python3 run_targets.py --client "NetScout" --approve-titles <fingerprint>
    python3 run_targets.py --client "NetScout" --cap 25

SWEEP CLASS, NEVER PRESS CLASS (REPORT_CONTRACT.md amendment v1.4). The
press renders Band 09 from the durable targets store and calls nobody. This
runner is what fills that store, on the operator's schedule, under the
operator's switch, exactly as the daily extract fills the notice store that
the L1 lane reads.

WHAT IT READS. The client's stored evidence pack, which already carries the
deterministic targeting specs the report printed. Nothing is re-derived
from a model and nothing new is retrieved from a federal source: the specs
are the report's own, so the people resolved here can only ever hang off a
record the report already cites.

GATES, IN ORDER, ALL LOUD.
  1. the Assess to Target operator door (data/review/<slug>.target_approval
     .json). Outreach is physically locked behind an explicit, journaled
     operator decision, and Apollo is named in that lock. This runner reads
     that gate and refuses when it is closed. It NEVER writes it.
  2. LILA_ENABLE_APOLLO and APOLLO_API_KEY. No code path here places a key.
  3. Every requested motion must have current approved titles bound to
     the same client, records, organization and search filters.

--dry-run prints the exact searches the step would send and calls nothing,
so the plan can be reviewed at zero spend. It reveals no identity, so it
runs whether or not the switch is on. --approve-titles requires an interactive
operator, the canonical saved evidence pack and an open Target gate. It records
one title set without running any search or granting any credit permission.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tools.env import load_env

load_env()

from agents.assessment_chain import canonical_slug
from agents.golden_press import targets_store
from tools import apollo_targets, target_approval_check
from tools.apollo_credits import CreditRefusal

_ROOT = Path(__file__).resolve().parent
pack_path = target_approval_check.pack_path


def load_specs(slug: str, root: Path, state_root: str = "") -> tuple:
    try:
        return target_approval_check.load_specs(slug, root, state_root)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc


def check_target_gate(client: str) -> None:
    """The Assess to Target operator door, read and never written.

    CONTRACT SURFACE (docs/CONTRACT_SURFACES.md, Assess -> Target operator
    door): the outreach lane, Apollo explicitly included, is locked behind
    an unrevoked proceed-to-Target decision AND a currently valid Assess
    approval. This step spends credits to resolve real people, so it sits
    behind that same door rather than beside it.
    """
    from agents.review import target_gate_status

    unlocked, problems = target_gate_status(client)
    if not unlocked:
        raise SystemExit(
            "Target is locked for this client, so the targeting supply step "
            "refuses:\n  - " + "\n  - ".join(problems)
            + "\nApprove the assessment and proceed to Target from the "
              "Review step in the Command Center. This runner never writes "
              "that decision.")


def _approval_view(request):
    return {
        "motion_id": request.motion_id,
        "fingerprint": request.fingerprint,
        "titles": request.titles,
        "searches": request.searches,
    }


def _approval_state(client, fingerprint, review_dir):
    """Rebuild one request from the canonical pack and the current Target gate."""
    from agents import review
    from agents.golden_press import title_approval

    slug = canonical_slug(client)
    directory = str(review_dir)
    pack_file = pack_path(slug, _ROOT)
    path = title_approval.approval_path(client, directory)
    history = path.parent / ".history" / path.name
    for item in (path, history, pack_file):
        if item.resolve() != item:
            raise ValueError("Linked approval or evidence paths are not supported.")
    if path.exists() and not path.is_file():
        raise ValueError("The saved approval is not a regular file.")
    ok, _ = review.target_gate_status(client, review_dir=directory)
    if not ok:
        raise ValueError("Current Assess and Target approvals are required.")
    specs, pack = target_approval_check.load_specs(slug, _ROOT)
    requests = target_approval_check.title_requests(client, specs, pack)
    matches = [req for req in requests if req.fingerprint == fingerprint]
    if len(matches) != 1:
        raise ValueError("No unique current title request matches. Repeat --dry-run.")
    request = matches[0]
    prior = path.read_bytes() if path.exists() else None
    if prior is not None:
        saved = json.loads(prior)
        if (
            not isinstance(saved, dict)
            or saved.get("client") != client
            or saved.get("version") != title_approval.TITLE_APPROVAL_VERSION
            or not isinstance(saved.get("motions"), dict)
            or "revoked_at" in saved
        ):
            raise ValueError("The previous title approval is revoked or inconsistent.")
        for motion, item in saved["motions"].items():
            if (
                not isinstance(item, dict)
                or not re.fullmatch("[0-9a-f]{64}", item.get("fingerprint", ""))
                or not isinstance(item.get("titles"), list)
                or not item["titles"]
                or any(not isinstance(t, str) or not t.strip() for t in item["titles"])
                or (motion == request.motion_id and "revoked_at" in item)
            ):
                raise ValueError("Review conflicting or revoked title decisions first.")
        current = saved["motions"].get(request.motion_id, {})
        if current.get("fingerprint") == fingerprint:
            target_approval_check.require_approved(client, request, review_dir=directory)
            return request, prior, True
    return request, prior, False


def _approve_titles(client, fingerprint):
    """An interactive vocabulary decision only. No transport, keys or supply."""
    import fcntl
    from datetime import UTC, datetime

    from agents.golden_press.title_approval import record_title_approval

    if not re.fullmatch("[0-9a-f]{64}", fingerprint):
        raise ValueError("Provide one complete fingerprint from --dry-run.")
    review_dir = _ROOT / "data" / "review"
    if Path(os.environ.get("LILA_REVIEW_DIR") or review_dir) != review_dir:
        raise ValueError("Use the canonical review directory for title approval.")
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError("Title approval requires an interactive terminal.")
    snapshot = _approval_state(client, fingerprint, review_dir)
    request, _, approved = snapshot
    if approved:
        print("This title set is already approved. Nothing changed.")
        return 0
    print(json.dumps({"client": client, **_approval_view(request)}, indent=2))
    print("This approves one search vocabulary only. No credits are granted or spent.")
    if input("Type APPROVE TITLES to confirm this scope: ") != "APPROVE TITLES":
        raise ValueError("Title approval cancelled.")
    # Lock the directory through the final compare and atomic write. The title
    # file is replaced during commit, so a lock on its old inode would be lost.
    fd = os.open(review_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if _approval_state(client, fingerprint, review_dir) != snapshot:
            raise ValueError("Title decisions changed. Review the current scope again.")
        record_title_approval(
            client, motion_id=request.motion_id, fingerprint=request.fingerprint,
            titles=request.titles, approved_at=datetime.now(UTC).isoformat(),
            review_dir=str(review_dir))
    finally:
        os.close(fd)
    print("Title set approved. No enrichment ran.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Targeting supply step (Band 09)", allow_abbrev=False)
    ap.add_argument("--client", required=True, action="append")
    ap.add_argument("--approve-titles", action="append", metavar="FINGERPRINT",
                    help="approve one exact title set interactively without spending credits")
    ap.add_argument("--cap", type=int,
                    help="maximum Apollo search calls this run")
    ap.add_argument("--per-account", type=int,
                    help="people to resolve per buying account (depth). "
                         "COVERAGE IS NOT AFFECTED: every account is always "
                         "searched. This only sets how deep each one goes.")
    ap.add_argument("--state-root",
                    help="override the press state directory (tests)")
    ap.add_argument("--dry-run", action="store_true",
                    help="print the planned searches and call nothing")
    ap.add_argument("--no-enrich", action="store_true",
                    help="search only; skip the billable work-email match")
    args = ap.parse_args()
    if len(args.client) != 1:
        ap.error("Provide exactly one client.")
    args.client = args.client[0]
    if args.approve_titles:
        if (len(args.approve_titles) != 1 or args.state_root is not None
                or args.dry_run or args.no_enrich or args.cap is not None
                or args.per_account is not None):
            ap.error("Use --approve-titles with one fingerprint and --client only.")
        try:
            return _approve_titles(args.client, args.approve_titles[0])
        except (OSError, ValueError, TypeError, KeyError, AttributeError,
                RuntimeError, EOFError, KeyboardInterrupt) as exc:
            print(f"[targets] REFUSED: {exc or 'approval interrupted'}", file=sys.stderr)
            return 2
    if args.cap is None:
        args.cap = apollo_targets.DEFAULT_CALL_CAP
    if args.per_account is None:
        args.per_account = 5

    slug = canonical_slug(args.client)
    specs, pack = load_specs(slug, _ROOT, args.state_root)
    # COVERAGE IS COMPLETE BY DEFAULT (operator ruling 2026-08-06). A pass
    # covers EVERY buying account the report cites. Nothing here trims the
    # spec list to fit a budget: the plan is costed whole, the cost is
    # alerted if it is large, and the operator decides. Depth per account is
    # the only dial, and it never removes an account.
    accounts = apollo_targets.dry_run(specs, per_page=args.per_account) \
        if specs else {"planned_calls": 0}
    print(f"[targets] {args.client}: {len(specs)} targeting spec(s) across "
          f"{accounts['planned_calls']} buying account(s) · FULL COVERAGE, "
          f"{args.per_account} per account", flush=True)
    if not specs:
        print("[targets] nothing to resolve: the report carries no targeting "
              "spec, so there is no organisation to search. Nothing written.",
              flush=True)
        return 0

    if args.dry_run:
        plan = apollo_targets.dry_run(specs, per_page=args.per_account)
        try:
            requests = target_approval_check.title_requests(args.client, specs, pack)
            plan["title_requests"] = [_approval_view(req) for req in requests]
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            plan["title_request_error"] = str(exc)
        print(json.dumps(plan, indent=2))
        status = ("HELD. Review the listed targeting issues."
                  if plan.get("rest_holds") or plan.get("title_request_error")
                  else f"{plan['planned_calls']} call(s) planned for {plan['endpoint']}.")
        print(f"[targets] DRY RUN: {status} Nothing was called and nothing "
              "was written.", flush=True)
        return 0

    check_target_gate(args.client)
    try:
        if not apollo_targets.apollo_enabled():
            raise apollo_targets.ApolloError("LILA_ENABLE_APOLLO is off.")
        if not apollo_targets.api_key():
            raise apollo_targets.ApolloError("APOLLO_API_KEY is not set.")
        try:
            for request in target_approval_check.title_requests(args.client, specs, pack):
                target_approval_check.require_approved(args.client, request)
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise apollo_targets.ApolloError(
                f"Title approval blocked supply. {exc}") from exc
        return _supply(args, slug, specs, pack)
    except apollo_targets.ApolloError as exc:
        print(f"[targets] REFUSED: {exc}", file=sys.stderr, flush=True)
        return 2
    except CreditRefusal as exc:
        print(f"[targets] REFUSED ON COST: {exc}", file=sys.stderr, flush=True)
        return 3


def _supply(args, slug, specs, pack):
    """Serialize refreshes so concurrent jobs cannot purchase the same rows."""
    import fcntl

    path = targets_store.store_path(slug, _ROOT)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".supply.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise apollo_targets.ApolloError("A contact refresh is already running.") from exc
        previous = targets_store.load(slug, _ROOT)
        if path.exists() and previous is None:
            raise apollo_targets.ApolloError("Saved contact records need review.")
        if args.cap < 1 or args.per_account < 1:
            raise apollo_targets.ApolloError("A positive call limit and depth are required.")
        if apollo_targets.dry_run(specs, per_page=args.per_account)["planned_calls"] > args.cap:
            raise apollo_targets.ApolloError("The search call limit cannot cover every account.")
        def confirm_scope():
            # Recheck the original snapshot at every paid batch and before commit.
            if previous != targets_store.load(slug, _ROOT) or (
                    previous is None and path.exists()):
                raise apollo_targets.ApolloError("Saved contacts changed during the refresh.")
            check_target_gate(args.client)
            live_specs, live_pack = load_specs(slug, _ROOT, args.state_root)
            if specs != live_specs or pack != live_pack:
                raise apollo_targets.ApolloError("The targeting scope changed during the refresh.")
            try:
                for requested in target_approval_check.title_requests(args.client, specs, pack):
                    target_approval_check.require_approved(args.client, requested)
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                raise apollo_targets.ApolloError("Search approval changed during the refresh.") from exc

        payload = apollo_targets.resolve(
            specs, call_cap=args.cap, per_page=args.per_account,
            previous=previous, enrich_emails=not args.no_enrich,
            before_match=confirm_scope)
        receipt = payload["receipt"]
        if previous and previous["contacts"] and (
                args.no_enrich or receipt.get("truncated") or not payload["contacts"]):
            print("[targets] Kept the previous store. No complete replacement supplied.")
            return 2
        confirm_scope()
        path = targets_store.write(slug, payload, _ROOT)
    print(f"[out:targets-store] {path}", flush=True)
    print(f"[targets] {receipt['spend_note']}", flush=True)
    if receipt.get("truncated"):
        print(f"[targets] CAPPED: {receipt['truncated_note']}", flush=True)
    spend = receipt.get("spend") or {}
    print(f"[targets] emails resolved: {receipt.get('emails_resolved', 0)} "
          f"of {receipt['contacts_written']} stored contact(s) · "
          f"{receipt.get('enrich_calls', 0)} enrichment call(s)", flush=True)
    print(f"[targets] credits: projected {spend.get('credits_projected')} · "
          f"actual {spend.get('credits_spent')} · balance "
          f"{spend.get('balance_before')} -> {spend.get('balance_after')}",
          flush=True)
    print(f"[targets] {receipt['contacts_written']} contact(s) stored with "
          f"apollo provenance retrieved {receipt['retrieved_at']}. Re-press "
          f"the report to render them in Band 09.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
