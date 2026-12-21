"""Read-only contact readiness for one or more private AE cards.

Only contacts chosen for this decision in the current assessment are in scope.
A saved contact never establishes ownership, outreach rights or buying status.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from pydantic import HttpUrl

from agents.assess.contracts import AssessRun
from agents.assess.investigation_inputs import _apollo_channels
from agents.golden_press import phone_policy
from agents.golden_press.person_screen import renderable

from .pursuit_inputs import _project, _record, _url
from .qualify import _named
from .research_event import compact

REQUIRED = 5


@dataclass(frozen=True)
class Contact:
    name: str
    organization: str
    role: str
    email: str = field(repr=False)
    phone: str = field(repr=False)
    source_url: str
    ask: str
    provider_id: str
    join_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Candidate:
    provider_id: str
    name: str
    organization: str
    role: str
    needs_email: bool
    needs_phone: bool
    join_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Coverage:
    ready: bool
    contacts: tuple[Contact, ...]
    missing: int
    reason: str
    candidates: tuple[Candidate, ...] = ()


def _hold(reason):
    return Coverage(False, (), REQUIRED, reason)


def _mobile_key(number):
    digits = re.sub(r"\D", "", number or "")
    return digits[1:] if len(digits) == 11 and digits.startswith("1") else digits


def _work_email(email):
    address = compact(email)
    if not re.fullmatch(r"[a-z0-9_.+'%-]+@[a-z0-9.-]+\.[a-z]{2,}", address):
        return False
    local, domain = address.split("@")
    return (
        "email_not_unlocked" not in local
        and local not in {"info", "office", "sales", "support", "noreply", "no-reply"}
        and domain
        not in {"gmail.com", "yahoo.com", "outlook.com", "icloud.com", "hotmail.com"}
    )


def _screened(saved):
    # Only an email deliverability flag can be resolved by a channel lookup.
    screen = saved.get("screen")
    if not renderable(screen) or screen.get("verdict") == "reject":
        return False
    flags = screen.get("findings", [])
    return (screen["state"] == "accepted" and not flags) or (
        screen["state"] == "accepted_with_flags"
        and saved.get("email_status") != "verified"
        and bool(flags)
        and all(f.get("rule_id") == "S8" for f in flags)
    )


def _channel_needs(target, saved, channels, cutoff, today):
    """Return missing fields only if the retained channels are consistent."""
    values, withheld = _apollo_channels(saved, cutoff)
    if (
        withheld
        or values != _record(channels)
        or values["email"] != target.email
        or values["phone"] != target.phone
        or values["email_status"] == "invalid"
    ):
        return None
    proof = target.channel_verification
    if target.phone:
        if not proof:
            return None
        stamp = proof.verified_at.date() if proof.verified_at else proof.verified_on
        if (
            proof.evidence_id != channels.evidence_id
            or proof.domain_catchall
            or any(
                getattr(proof, k) != values[k]
                for k in ("email_status", "phone_type", "phone_status", "dnc_status")
            )
            or (proof.verified_at or proof.verified_on).isoformat()
            != (values.get("verified_at") or values.get("verified_on"))
            or not 0 <= (today - stamp).days <= 90
        ):
            return None
    elif proof is not None:
        return None
    mobile = values["phone_type"] == "mobile"
    if mobile:
        if (
            values["phone_status"] != "valid_number"
            or values["dnc_status"] != "not_found"
            or not re.fullmatch(r"\+?[0-9 ()-]+", target.phone)
            or not 8 <= len(_mobile_key(target.phone)) <= 15
        ):
            return None
    elif any(p.get("type") == "mobile" for p in saved.get("phones", [])):
        # A malformed or future observation is not a reason to buy again.
        return None
    needs_email = values["email_status"] != "verified"
    if target.email and not _work_email(target.email):
        return None
    return needs_email, not mobile


def _match(target, source, decision, cutoff, today):
    """Reconstruct the saved identity/channel pair before using either field."""
    if (
        target.source_kind != "apollo"
        or not _url(target.source_url)
        or len(target.name.split()) < 2
        or not all(
            _named(x)
            for x in (
                target.name,
                target.role,
                target.organization,
                target.reason_to_contact,
                target.next_ask,
            )
        )
        or len(target.evidence) != 2
        or any(
            ref.source_url != target.source_url
            or ref.primary_source
            or ref.kind.value != "web_lead"
            or ref.evidence_id != f"ev:investigation:{ref.record_hash}"
            or (ref.retrieved_at and ref.retrieved_at > cutoff)
            for ref in target.evidence
        )
    ):
        return None
    refs = {ref.source_name: ref for ref in target.evidence}
    identity = refs["Apollo saved contact"]
    channels = refs["Apollo saved contact channels"]
    saved = _record(identity)
    provider_id = saved["contact_id"]
    joined = saved["join_record_ids"]
    if not isinstance(joined, list):
        return None
    join_ids = tuple(
        sorted({source.subject_id, source.source_record_id}.intersection(joined))
    )
    provenance = saved["provenance"]
    retrieved = date.fromisoformat(provenance["retrieved_at"])
    allowed_orgs = {
        compact(s) for s in (source.agency, source.component, *decision.routes) if s
    }
    if (
        not join_ids
        or not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", provider_id)
        or not _named(provider_id)
        or not _screened(saved)
        or provenance.get("class") != "apollo"
        or retrieved > cutoff.date()
        or not 0 <= (today - retrieved).days <= 90
        or not _named(saved.get("spec_id"))
        or saved.get("role_conflict")
        or saved.get("excluded_reason")
        or saved.get("email_domain_catchall")
        or saved.get("name") != target.name
        or saved.get("title") != target.role
        or saved.get("organization") != target.organization
        or compact(target.organization) not in allowed_orgs
        or any(
            p.get("class") != "apollo"
            for p in saved.get("field_provenance", {}).values()
        )
    ):
        return None
    url = saved.get("linkedin_url") or "https://app.apollo.io/#/contacts/" + provider_id
    if HttpUrl(url) != target.source_url:
        return None
    if saved.get("linkedin_url"):
        host = target.source_url.host or ""
        if host != "linkedin.com" and not host.endswith(".linkedin.com"):
            return None
    needs = _channel_needs(target, saved, channels, cutoff, today)
    if needs is None:
        return None
    needs_email, needs_phone = needs
    if needs_email or needs_phone:
        return Candidate(
            provider_id,
            target.name,
            target.organization,
            target.role,
            needs_email,
            needs_phone,
            join_ids,
        )
    # Reuse the native channel, age and identity checks on this exact decision.
    if not any(
        (c.name, c.organization, c.source_url, c.ask)
        == (target.name, target.organization, str(target.source_url), target.next_ask)
        for c in decision.contacts
    ):
        return None
    return Contact(
        target.name,
        target.organization,
        target.role,
        target.email,
        target.phone,
        str(target.source_url),
        target.next_ask,
        provider_id,
        join_ids,
    )


def _coverage(decision, source, targets, cutoff, today):
    if decision.blocked:
        return _hold("Resolve the pursuit hold before selecting contacts.")
    if source is None or not targets:
        return _hold("Find five people tied to this pursuit and confirm their roles.")
    # Ignore exact repeats. Conflicting identities or shared channels need
    # investigation, even if only one of the conflicting rows would pass.
    owners = defaultdict(set)
    rows = {}
    for target in targets:
        if target.source_kind != "apollo":
            continue
        try:
            row = _match(target, source, decision, cutoff, today)
        except (ValueError, KeyError, TypeError, AttributeError):
            row = None
        keys = [("person", compact(target.name), compact(target.organization))]
        if target.email:
            keys.append(("email", compact(target.email)))
        if target.phone:
            keys.append(("phone", _mobile_key(target.phone)))
        for ref in target.evidence:
            raw = _record(ref)
            provider_id = raw.get("contact_id") or raw.get("provider_contact_id")
            if isinstance(provider_id, str) and provider_id:
                keys.append(("id", provider_id))
            # Suppression can remove the selected phone from LeadTarget. Keep
            # a veto on the same number under a second provider identity.
            for entry in (
                (raw.get("phones") or []) if isinstance(raw.get("phones"), list) else ()
            ):
                if (
                    isinstance(entry, dict)
                    and isinstance(entry.get("number"), str)
                    and (
                        entry.get("dnc_status_cd") in ("listed", "found")
                        or entry.get("status_cd") == "invalid"
                    )
                ):
                    owners[("phone", _mobile_key(entry["number"]))].add(None)
        for key in keys:
            owners[key].add(row)
        if row:
            rows[row] = keys
    unique = [r for r, keys in rows.items() if all(len(owners[k]) == 1 for k in keys)]
    contacts = tuple(r for r in unique if isinstance(r, Contact))
    missing = max(0, REQUIRED - len(contacts))
    if not missing:
        return Coverage(
            True,
            contacts,
            0,
            "Five or more people have a verified work email and mobile.",
        )
    candidates = tuple(r for r in unique if isinstance(r, Candidate))
    return Coverage(
        False,
        contacts,
        missing,
        f"Find {missing} more {'person' if missing == 1 else 'people'} with a verified work email and mobile.",
        candidates,
    )


def coverage_many(run: AssessRun, *, today: date, decision_ids) -> dict[str, Coverage]:
    """One Press pass, with no file, provider or approval changes."""
    wanted = dict.fromkeys(decision_ids)
    if not wanted:
        return {}
    if not phone_policy.include_mobile():
        return dict.fromkeys(
            wanted, _hold("Mobile details are hidden for this workspace.")
        )
    try:
        projections = _project(run, today=today)
    except (ValueError, KeyError, TypeError, AttributeError):
        return dict.fromkeys(
            wanted, _hold("Refresh the current assessment before reviewing contacts.")
        )
    result = {}
    for decision, source, targets in projections:
        if decision.id in wanted:
            result[decision.id] = (
                _hold("Resolve the duplicate pursuit before selecting contacts.")
                if decision.id in result
                else _coverage(decision, source, targets, run.as_of, today)
            )
    absent = _hold("Reopen a pursuit in the current assessment.")
    return {key: result.get(key, absent) for key in wanted}


def coverage(run: AssessRun, *, today: date, decision_id: str) -> Coverage:
    return coverage_many(run, today=today, decision_ids=(decision_id,))[decision_id]
