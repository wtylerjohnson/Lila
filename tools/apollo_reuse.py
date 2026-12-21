"""Select saved work emails before a paid match. No store writes or requests."""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date


def _key(value):
    return " ".join(value.casefold().split()) if isinstance(value, str) else ""


def _scope(row):
    """Require the same anchor and complete sets of served specs and records."""
    anchor = row.get("spec_id")
    specs = row.get("spec_ids", [anchor])
    joins = row.get("join_record_ids")
    for values in (specs, joins):
        if (
            not isinstance(values, list)
            or not values
            or not all(_key(v) for v in values)
        ):
            return None
    if anchor in specs:
        return anchor, frozenset(specs), frozenset(joins)
    return None


def _fresh(proof, today):
    if not isinstance(proof, dict) or proof.get("class") != "apollo":
        return False
    try:
        stamp = date.fromisoformat(proof.get("retrieved_at"))
    except (TypeError, ValueError):
        return False
    return 0 <= (today - stamp).days <= 90


def _verified(row, today):
    screen = row.get("screen") or {}
    overrides = row.get("field_provenance", {})
    email = _key(row.get("email"))
    if not re.fullmatch(r"[a-z0-9_.+'%-]+@[a-z0-9.-]+\.[a-z]{2,}", email):
        return False
    local, domain = email.split("@")
    return (
        "email_not_unlocked" not in local
        and local not in {"info", "office", "sales", "support", "noreply", "no-reply"}
        and domain
        not in {"gmail.com", "yahoo.com", "outlook.com", "icloud.com", "hotmail.com"}
        and row.get("email_status") == "verified"
        and not row.get("email_locked")
        and screen.get("state") == "accepted"
        and screen.get("verdict", "pass") == "pass"
        and not screen.get("findings")
        and _fresh(row.get("provenance"), today)
        and isinstance(overrides, dict)
        and all(_fresh(proof, today) for proof in overrides.values())
    )


def _check(row, identity):
    from tools.apollo_targets import _identity_keys

    screen = row.get("screen") or {}
    phones = row.get("phones", [])
    if (
        not isinstance(screen, dict)
        or screen.get("state") == "rejected"
        or screen.get("verdict") == "reject"
        or not isinstance(screen.get("findings", []), list)
        or any(
            not isinstance(f, dict) or f.get("verdict") == "reject"
            for f in screen.get("findings", [])
        )
        or any(
            row.get(k)
            for k in (
                "excluded_reason",
                "role_conflict",
                "email_domain_catchall",
                "do_not_contact",
                "do_not_call",
                "unsubscribed",
                "dnc",
            )
        )
        or _key(row.get("email_status"))
        in {"invalid", "bounced", "unsubscribed", "catch_all", "catchall"}
        or not isinstance(phones, list)
        or any(
            not isinstance(p, dict)
            or _key(p.get("dnc_status_cd") or p.get("dnc_status"))
            in {"found", "listed"}
            or _key(p.get("status_cd") or p.get("phone_status")) == "invalid"
            for p in [row, *phones]
        )
    ):
        raise ValueError("An Apollo contact is suppressed or disputed.")

    # A suppression or identity dispute applies to all joins for the ID,
    # including a stale record with a different set of joins.
    keys = _identity_keys(row)
    if "_surname_mask" in row:
        mask = row["_surname_mask"]
        if not isinstance(mask, str) or not re.fullmatch(r"[^\s*]{2}\*+[^\s*]", mask):
            raise ValueError("Unusable Apollo surname mask.")
        keys["first_name"] = keys.pop("name", "")
    keys["email"] = _key(row.get("email"))
    for field, value in keys.items():
        if value and identity.setdefault(field, value) != value:
            raise ValueError("Conflicting Apollo identity.")


def _agree(current, saved):
    from tools.apollo_targets import _matches_search_name

    name = _key(saved.get("name"))
    if name and _key(current.get("name")) and not _matches_search_name(current, name):
        raise ValueError("Conflicting Apollo name.")
    return (
        len(name.split()) >= 2
        and not saved.get("_surname_mask")
        and all(
            _key(row.get(k))
            for row in (current, saved)
            for k in ("organization", "title", "name")
        )
    )


def split_cached(rows, previous, *, today: date) -> tuple[list[dict], list[dict]]:
    """Return requests and original reusable rows, bounded by the current search.

    Expiry and changed joins require a new match. A dispute on the same
    provider ID blocks the whole request before any credit can be spent.
    """
    from tools.apollo_targets import _contact_id

    previous = previous or {}
    identities = defaultdict(dict)
    for row in rows:
        person_id = _contact_id(row.get("contact_id"))
        if not person_id:
            raise ValueError("Missing Apollo contact ID.")
        _check(row, identities[person_id])
    for item in previous.get("receipt", {}).get("screened_out", []):
        if (
            not isinstance(item, dict)
            or _contact_id(item.get("contact_id")) in identities
        ):
            raise ValueError("A selected Apollo contact was excluded.")
    by_id = defaultdict(list)
    for saved in previous.get("contacts", []):
        if not isinstance(saved, dict):
            continue
        person_id = _contact_id(saved.get("contact_id"))
        if person_id in identities:
            _check(saved, identities[person_id])
            by_id[person_id].append(saved)

    requests, reusable = [], []
    for current in rows:
        scope = _scope(current)
        match = None
        for saved in by_id[current["contact_id"]]:
            if not _agree(current, saved):
                continue
            if scope and scope == _scope(saved) and _verified(saved, today):
                if match is not None and saved != match:
                    raise ValueError("More than one saved Apollo contact matches.")
                match = saved
        if match is None:
            requests.append(current)
        else:
            reusable.append(match)
    return requests, reusable
