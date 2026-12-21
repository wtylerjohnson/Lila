"""Read-only operator inputs from native Assess and its in-memory Press.

The unit is a buying decision or an explicitly separate investigation. A
partner link is evidence on that decision, never another opportunity. This
view cannot publish, change qualification, or grant permission to contact.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime, time

from agents.assess.contracts import AssessRun, IntelligenceStatus, LiveClassification
from agents.assess.research_subjects import digest
from tools.api.forecasts.posture import withdrawal_evidence

from .enums import AssessmentSubjectKind, LeadTier
from .from_assess import _coverage_hold, _partners_by_link
from .press import run_press
from .qualify import _named
from .research_bridge import overlay_for
from .research_event import compact, contact_gaps, event_gaps


@dataclass(frozen=True)
class Contact:
    name: str
    organization: str
    ask: str
    source_url: str


@dataclass(frozen=True)
class Decision:
    id: str
    title: str
    agency: str
    subject_id: str
    status: str
    requirement: str
    ask: str
    routes: tuple[str, ...]
    contacts: tuple[Contact, ...]
    evidence: tuple[str, ...]
    deadline: date | None = None
    blocked: str = ""
    known: bool = False
    window_end: date | None = None


_RETIRED = {IntelligenceStatus.INVALIDATED, IntelligenceStatus.RETIRED}
_CLOSED = {LiveClassification.AWARDED_OR_CLOSED, LiveClassification.EXCLUDED}


def _id(parent, detail=()):
    # Use the exact client and stable native family, never the slug, title,
    # assessment ID, notice revision, seller path or mutable content digest.
    scope = parent.scope.model_dump(mode="json")
    scope["agencies"].sort(key=lambda a: (a["name"], a["abbr"] or ""))
    return digest(
        [
            "pursuit.v1",
            parent.client_name,
            scope,
            parent.subject_kind.value,
            parent.subject_id,
            parent.agency,
            detail,
        ]
    )


def _url(url):
    return (
        str(url) if url.scheme == "https" and not (url.username or url.password) else ""
    )


def _sources(refs):
    return tuple(dict.fromkeys(_url(ref.source_url) or ref.evidence_id for ref in refs))


def _record(ref):
    if hashlib.sha256(ref.excerpt.encode()).hexdigest() != ref.record_hash:
        return {}
    try:
        raw = json.loads(ref.excerpt)
    except ValueError:
        return {}
    return raw if isinstance(raw, dict) else {}


def _bound_employer(target, channel):
    """A declared route does not establish who employs the contact."""
    proof = _record(channel)
    if proof.get("name") != target.name:
        return False
    if target.source_kind == "apollo":
        # Native Apollo imports retain identity and channels separately.
        provider_id = proof.get("provider_contact_id")
        if not provider_id:
            return False
        records = (
            _record(ref)
            for ref in target.evidence
            if ref.source_url == target.source_url
        )
        matches = [row for row in records if row.get("contact_id") == provider_id]
        if len(matches) != 1 or matches[0].get("name") != target.name:
            return False
        proof = matches[0]
    return (
        proof.get("organization") == target.organization
        and not proof.get("role_conflict")
        and not proof.get("excluded_reason")
        and not proof.get("email_domain_catchall")
    )


def _contacts(targets, cutoff, current):
    """Select current, source-bound channels without copying private channels."""
    result = {}
    excluded = set()
    for target in targets:
        key = (compact(target.name), compact(target.organization))
        proof = target.channel_verification
        if proof and (
            proof.dnc_status == "listed"
            or proof.phone_status == "invalid"
            or proof.email_status == "invalid"
        ):
            excluded.add(key)
        if (
            not proof
            or proof.dnc_status != "not_found"
            or proof.domain_catchall
            or not _named(target.name)
            or not _named(target.organization)
            or not _url(target.source_url)
            or contact_gaps(target, cutoff)
            or contact_gaps(target, current)
        ):
            continue
        refs = [ref for ref in target.evidence if ref.evidence_id == proof.evidence_id]
        if (
            len(refs) != 1
            or refs[0].source_url != target.source_url
            or not _bound_employer(target, refs[0])
            or any(
                ref.retrieved_at
                and (not ref.retrieved_at.tzinfo or ref.retrieved_at > cutoff)
                for ref in target.evidence
            )
        ):
            continue
        result[key] = Contact(
            target.name, target.organization, target.next_ask, str(target.source_url)
        )
    return tuple(row for key, row in result.items() if key not in excluded)


def _research(parent, lead, current, stop):
    source = parent.research_subject
    overlay = overlay_for(source)
    event = overlay.buying_event if overlay else None
    if source.source_kind == "forecast" and withdrawal_evidence(
        json.loads(source.source_payload_json)
    ):
        stop = "The source withdrew this forecast. Check for a separate successor."

    def investigation(
        review,
        targets,
        *,
        detail=(),
        title=parent.title,
        deadline=None,
        routes=(),
        blocked="",
        status="Research",
    ):
        if review:
            if review.status in {"rejected", "deprioritized"}:
                blocked = f"The reviewer {review.status} this investigation."
            # Native investigations are often reviewed after the sweep cutoff.
            if review.reviewed_at.date() > current.date():
                blocked = "Review date is in the future."
        if deadline and deadline <= current.date():
            blocked = "The buying decision date has arrived. Confirm a new decision."
        refs = (*source.evidence, *(review.evidence if review else ()))
        decision = Decision(
            _id(parent, detail),
            title,
            parent.agency,
            parent.subject_id,
            status,
            review.buyer_requirement if review else source.evidence[0].excerpt,
            review.next_ask if review else source.next_ask,
            routes,
            _contacts(targets, parent.as_of, current),
            _sources(refs),
            deadline,
            stop or blocked,
            bool(review and review.status == "known_opportunity"),
        )
        return decision, targets

    if event:
        gaps = event_gaps(
            event,
            overlay.research.evidence,
            parent.targets,
            as_of=current,
            client_name=parent.client_name,
        )
        blocked = (lead.next_action.blocked_by if lead else "") or next(iter(gaps), "")
        if not lead or lead.lead_tier not in {LeadTier.LEAD_T1, LeadTier.LEAD_T2}:
            blocked = blocked or "Recheck the proposed buying event."
        supplier_basis = _named(event.supplier) and not any(
            reason.startswith(("seller_route:", "named supplier")) for reason in gaps
        )
        yield investigation(
            parent.research,
            parent.targets,
            detail=("event", event.event_id),
            deadline=event.decision_date,
            routes=(event.supplier,) if supplier_basis else (),
            blocked=blocked,
            status="Event review" if blocked else "Buying decision",
        )
    else:
        yield investigation(parent.research, parent.targets)
    if overlay:
        for item in overlay.investigations:
            yield investigation(
                item.research,
                item.targets,
                detail=("investigation", item.investigation_id),
                title=f"{parent.title} / {item.scope}",
            )


def decisions(run: AssessRun, *, today: date) -> tuple[Decision, ...]:
    """Return decisions in assessment order without private channels."""
    return tuple(d for d, _, _ in _project(run, today=today))


def _project(run: AssessRun, *, today: date):
    """Keep each decision alongside only its own source and reviewed targets.

    Two investigations on the same source can have different participants.
    Never join the contacts back to a decision using subject_id alone.
    """
    if today < run.as_of.date():
        raise ValueError("review date precedes the assessment")
    current = max(run.as_of, datetime.combine(today, time.min, tzinfo=run.as_of.tzinfo))
    receipt = run_press(assess=run, client_name=run.client_name)
    leads = {lead.lead_id: lead for lead in receipt.leads}
    live = {s.record_id: s for s in run.live.records}
    horizon = {s.thesis_id: s for s in run.horizon.items}
    linked = _partners_by_link(run)
    stop = _coverage_hold(run.coverage) or ""
    if run.approval_status == "rejected":
        stop = "This assessment was rejected."
    result = []
    for parent in receipt.parents:
        if parent.subject_kind == AssessmentSubjectKind.PARTNER_LINK:
            continue
        if len(parent.lead_ids) > 1:
            raise ValueError("ambiguous buying decision in native assessment")
        lead = leads[parent.lead_ids[0]] if parent.lead_ids else None
        blocked = stop
        if lead and lead.lead_tier == LeadTier.REJECT:
            blocked = "This lead was rejected."
        if parent.research_subject:
            result.extend(
                (decision, parent.research_subject, targets)
                for decision, targets in _research(parent, lead, current, blocked)
            )
            continue

        # Assess links use untyped IDs. Never attach an ambiguous partner edge.
        linked_paths = linked.get(parent.subject_id, ())
        if parent.subject_id in live and parent.subject_id in horizon:
            linked_paths = ()
        paths = [
            p
            for p in linked_paths
            if p.status not in _RETIRED and _named(p.partner_name)
        ]
        window_end = None
        if parent.subject_kind == AssessmentSubjectKind.LIVE_SOLICITATION:
            record = live[parent.subject_id]
            status = (
                "Notice review"
                if record.classification == LiveClassification.BID_NOW
                else record.classification.value.replace("_", " ").capitalize()
            )
            refs = record.authoritative_evidence
            deadline = record.response_deadline
            requirement = record.requirement_excerpt or ""
            if record.classification in _CLOSED or record.recommendation == "no_bid":
                blocked = "The notice is closed, excluded or marked no bid."
            elif deadline and deadline <= today:
                blocked = (
                    "The notice reached its response deadline. Check for a successor."
                )
            elif (
                record.classification == LiveClassification.UNSCREENED
                or record.attachment_gap
            ):
                blocked = "Complete the notice and attachment review."
            elif not requirement or record.recommendation == "none":
                blocked = "Establish the buyer requirement before selecting a play."
            ask = (
                paths[0].next_validation_step
                if paths
                else f"Who owns the requirement for {record.title} and which route can supply it?"
            )
        else:
            thesis = horizon[parent.subject_id]
            status = "Opportunity thesis"
            refs = (*thesis.evidence, *thesis.counterevidence)
            requirement = thesis.predicted_event
            deadline = None  # A projected window is not a response deadline.
            window_end = thesis.projected_window.end
            ask = thesis.watch_trigger
            if thesis.status in _RETIRED:
                blocked = "This forecast was retired or invalidated."
            elif window_end and window_end < today:
                blocked = "The projected window ended. Refresh the forecast."
        if lead and lead.lead_tier in {LeadTier.HOLD, LeadTier.WATCH}:
            status = f"{status} / {lead.lead_tier.value.capitalize()}"
        decision = Decision(
            _id(parent),
            parent.title,
            parent.agency,
            parent.subject_id,
            status,
            requirement,
            ask,
            tuple(dict.fromkeys(p.partner_name for p in paths)),
            (),
            _sources((*refs, *(e for p in paths for e in p.evidence))),
            deadline,
            blocked,
            window_end=window_end,
        )
        result.append((decision, None, ()))
    return tuple(result)
