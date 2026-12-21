"""Read-only binding of approved search titles to exact saved evidence.

Both the supply runner and AE review use the same deterministic checks. This
module does no enrichment, records no decisions and loads no credentials.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from agents.assessment_chain import canonical_slug
from agents.golden_press import motions, targeting_rules, title_approval, title_strategy
from agents.golden_press.press_time import local_press_date
from agents.golden_press.records import EvidencePack

Role = tuple[str, str, str]


def _normalize(text: str) -> str:
    return " ".join(text.split()).casefold() if isinstance(text, str) else ""


def role_key(record_id: str, organization: str, title: str) -> Role:
    """Source record IDs remain case-sensitive. No fuzzy names or title aliases."""
    return record_id, _normalize(organization), _normalize(title)


def pack_path(slug: str, root: Path, state_root: str = "") -> Path:
    base = (
        Path(state_root)
        if state_root
        else Path(root) / "data" / "state" / "candidate_review_v1" / slug
    )
    return base / f"{slug}.golden_report.evidence_pack.json"


def load_specs(
    slug: str, root: Path, state_root: str = ""
) -> tuple[list, EvidencePack]:
    """Use sealed specs, or replay the pre-targeting pack at its original press date."""
    path = pack_path(slug, root, state_root)
    try:
        pack = EvidencePack.model_validate_json(path.read_bytes())
    except OSError as exc:
        raise ValueError(f"No saved evidence pack at {path}.") from exc
    except ValueError as exc:
        raise ValueError(f"Unreadable evidence pack at {path}.") from exc
    if pack.targeting:
        return list(pack.targeting.get("specs") or []), pack

    from agents.golden_press.decision_rules import build_decisions

    stamp = local_press_date(pack.generated_at)
    refreshed = build_decisions(
        pack, today=date.fromisoformat(stamp) if stamp else None
    )
    # Retain notice-store decisions without reopening the live store.
    if (pack.decisions or {}).get("r2"):
        refreshed["r2"] = pack.decisions["r2"]
    pack.decisions = refreshed
    return list(targeting_rules.build_targeting(pack).get("specs") or []), pack


@dataclass(frozen=True)
class TitleRequest:
    motion_id: str
    fingerprint: str
    titles: tuple[str, ...]
    roles: frozenset[Role]
    searches: tuple[dict, ...]


def _strings(values: list, *, required: bool = True) -> list[str]:
    if (
        not isinstance(values, list)
        or (required and not values)
        or not all(_normalize(value) for value in values)
    ):
        raise ValueError("Missing or invalid targeting field.")
    return sorted(set(values))


def organization_scope(org: dict) -> tuple[str | None, str | None]:
    """Validate optional REST identifiers before approval and paid search."""
    if not isinstance(org, dict):
        raise TypeError("Invalid targeting organization.")
    org_id = org.get("apollo_id")
    domain = org.get("domain")
    if org_id is not None and (
        not isinstance(org_id, str) or not re.fullmatch(r"[0-9a-fA-F]{24}", org_id)
    ):
        raise ValueError("Invalid Apollo organization ID.")
    if domain is not None and (
        not isinstance(domain, str)
        or len(domain) > 253
        or not domain.isascii()
        or domain.lower().startswith("www.")
        or not re.fullmatch(
            r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",
            domain.lower(),
        )
    ):
        raise ValueError("Invalid targeting domain.")
    return (org_id.lower() if org_id else None, domain.lower() if domain else None)


def title_requests(client: str, specs: list, pack: EvidencePack) -> list[TitleRequest]:
    """Bind each proposed title to the distinct organization and record it serves."""
    if not isinstance(pack, EvidencePack) or pack.client_name != client:
        raise ValueError("A matching client evidence pack is required.")
    if not specs or not all(isinstance(spec, dict) for spec in specs):
        raise ValueError("No valid targeting specifications.")
    _strings([spec.get("spec_id") for spec in specs])
    counts = Counter(row.record_id for row in pack.records)
    bindings = {}
    for spec in specs:
        org = spec.get("target_org")
        if (
            not isinstance(org, dict)
            or not _normalize(org.get("name"))
            or org.get("kind") not in {"paper_holder", "buying_component"}
            or spec.get("row_class") not in targeting_rules.ROW_CLASSES
        ):
            raise ValueError("Missing or invalid targeting organization.")
        org_id, domain = organization_scope(org)
        ids = _strings(spec.get("join_record_ids"))
        if any(counts[rid] != 1 for rid in ids):
            raise ValueError(
                "Each targeting record must occur exactly once in the pack."
            )
        if "join_records" in spec:
            joins = spec["join_records"]
            if not isinstance(joins, list) or not all(
                isinstance(j, dict) for j in joins
            ):
                raise ValueError("Invalid targeting joins.")
            if _strings([j.get("record_id") for j in joins]) != ids:
                raise ValueError("Targeting joins disagree with the record IDs.")
        # R1 and R2 can reuse a spec ID for the same search with different records.
        binding = {
            "spec_id": spec["spec_id"],
            "organization": org["name"],
            "apollo_id": org_id,
            "domain": domain,
            "strategy": motions.strategy_key(spec),
            "titles": _strings(spec.get("person_titles")),
            "seniorities": _strings(spec.get("person_seniorities", []), required=False),
            "locations": _strings(spec.get("person_locations", []), required=False),
        }

        if bindings.setdefault(spec["spec_id"], binding) != binding:
            raise ValueError("One spec ID names conflicting searches.")

    requests = []
    for motion in motions.build_motions(specs):
        ids = set(motion["join_record_ids"])
        rows = [r.model_dump(mode="json") for r in pack.records if r.record_id in ids]
        # The motion alone carries separate unions of organizations and records.
        # Preserve the actual pairings so swapping two employers stales consent.
        searches = sorted(
            (
                {
                    **bindings[spec["spec_id"]],
                    "record_ids": _strings(spec["join_record_ids"]),
                }
                for spec in motion["specs"]
            ),
            key=lambda item: (item["spec_id"], item["record_ids"]),
        )
        payload = title_strategy.inference_payload(
            motion,
            capability={
                "client": client,
                "research": pack.research,
                "searches": searches,
            },
            records=rows,
            rules_version=targeting_rules.TARGETING_RULES_VERSION,
        )
        roles = frozenset(
            role_key(rid, item["organization"], title)
            for item in searches
            for rid in item["record_ids"]
            for title in item["titles"]
        )
        titles = tuple(sorted({t for item in searches for t in item["titles"]}))
        requests.append(
            TitleRequest(
                motion["motion_id"],
                title_strategy.fingerprint(payload),
                titles,
                roles,
                tuple(searches),
            )
        )
    if not requests or len({r.motion_id for r in requests}) != len(requests):
        raise ValueError("Missing or ambiguous targeting motion.")
    return requests


def require_approved(
    client: str, request: TitleRequest, *, review_dir: str | None = None
) -> None:
    """Check the established gates and the actual title list, without changing either."""
    if not request.motion_id or not request.fingerprint or not request.titles:
        raise ValueError("Missing title approval inputs.")
    ok, problems = title_approval.supply_may_run(
        client,
        motion_id=request.motion_id,
        fingerprint=request.fingerprint,
        review_dir=review_dir,
    )
    if not ok:
        raise ValueError(
            f"{request.motion_id} requires approval. " + " ".join(problems)
        )
    saved = title_approval.load_title_approval(client, review_dir) or {}
    entry = (saved.get("motions") or {}).get(request.motion_id) or {}
    if (
        saved.get("client") != client
        or saved.get("version") != title_approval.TITLE_APPROVAL_VERSION
        or saved.get("revoked_at")
        or entry.get("revoked_at")
        or entry.get("fingerprint") != request.fingerprint
        or {_normalize(t) for t in _strings(entry.get("titles"))}
        != {_normalize(t) for t in request.titles}
    ):
        raise ValueError(f"Check the approved titles for {request.motion_id}.")


def approved_roles(client: str, *, root: Path, review_dir: str) -> frozenset[Role]:
    """Read the saved pack only. A missing or stale approval contributes no roles."""
    try:
        specs, pack = load_specs(canonical_slug(client), root)
        requests = title_requests(client, specs, pack)
        roles = set()
        for request in requests:
            try:
                require_approved(client, request, review_dir=review_dir)
            except ValueError:
                continue
            roles.update(request.roles)
        return frozenset(roles)
    except (OSError, ValueError, RuntimeError, AttributeError, TypeError, KeyError):
        return frozenset()
