"""Local evidence review. Only a confirmed preview can commit feedback."""

from __future__ import annotations

import hmac
from datetime import date
from pathlib import Path

from flask import make_response, redirect, render_template_string, request, url_for
from pydantic import ValidationError

from agents.leadgen.pursuit_intake import Choice, Intake, fingerprint, scan, stage
from agents.leadgen.pursuit_memory import ACCESS, KINDS, ORGANIZATION, TEAM, Conflict
from agents.leadgen.pursuit_plays import review
from agents.leadgen.pursuit_source import read_source
from agents.workstations import WorkstationError
from ui.pursuits import _current, _token


def _scan(form, **context):
    if len(request.files.getlist("file")) > 1 or set(request.files) - {"file"}:
        raise ValueError("Choose a single source file for this pursuit.")
    upload = request.files.get("file")
    text = form.get("passage", "")
    medium = form.get("medium", "")
    label = " ".join(form.get("label", "").split())
    day = form.get("observed_on", "")
    if upload and upload.filename:
        if text.strip():
            raise ValueError("Choose one file or one pasted passage.")
        source = read_source(upload.read(500_001), filename=upload.filename)
        text = source.text
        if not upload.filename.lower().endswith(".txt"):
            medium = source.medium
        label = label or source.label
        if source.observed_on:
            if day and day != source.observed_on.isoformat():
                raise ValueError(
                    "The date differs from the email header. Leave the date blank to use the header."
                )
            day = source.observed_on.isoformat()
    if not day:
        raise ValueError("Enter the original date of the message or conversation.")
    return scan(
        text, medium=medium, label=label, observed_on=date.fromisoformat(day), **context
    )


def _choices(form, packet):
    choices = []
    for i in range(len(packet.items)):
        verdict = form.get(f"decision_{i}", "skip")
        active = verdict == "approve"
        choices.append(
            Choice(
                verdict=verdict,
                organization=form.get(f"org_{i}", "") if active else "",
                expires_on=(form.get(f"date_{i}") or None) if active else None,
            )
        )
    return tuple(choices)


def _rows(packet, choices, book, selected, ae, today):
    marks = {r.fingerprint: r for r in book.reviews}
    for i, (item, pick) in enumerate(zip(packet.items, choices, strict=True)):
        mark = marks.get(fingerprint(packet, item, selected, ae, book))
        if item.kind in TEAM:
            scope = "Team · this pursuit"
        elif item.kind == "excluded":
            scope = f"{ae} · all {selected.agency} pursuits in this scope"
        elif item.kind in ACCESS:
            scope = f"{ae} · matching organization across this client scope"
        else:
            scope = f"{ae} · this pursuit"
        yield {
            "i": i,
            "item": item,
            "pick": pick,
            "mark": mark,
            "label": KINDS[item.kind],
            "scope": scope,
            "needs_org": item.kind in ORGANIZATION,
            "needs_date": item.kind in ACCESS,
            "expired": bool(item.expires_on and item.expires_on < today),
        }


def intake_page(
    server, run, inputs, decision, book, store, ae, today, before, *, token
):
    """Packets contain only exact excerpts and metadata, never the submitted file."""
    form = request.form
    action = form.get("action", "") if request.method == "POST" else "open"
    back = url_for(
        "pursuits", client_name=run.client_name, ae=ae, decision_id=decision.id
    )
    start = url_for(
        "pursuit_intake",
        client_name=run.client_name,
        ae=ae,
        decision_id=decision.id,
        run_id=run.run_id,
    )
    bind = {
        "client_name": run.client_name,
        "ae": ae,
        "decision_id": decision.id,
        "run_id": run.run_id,
        "revision": book.revision,
        "token": token,
    }
    routes = before["selected"]["routes"]
    packet = after = None
    payload = signature = confirmation = error = ""
    choices = ()
    changes = []
    status = 200
    try:
        if request.method == "POST" and any(len(form.getlist(k)) != 1 for k in form):
            raise Conflict("Duplicate form fields. Reopen source review.")
        if action == "scan":
            packet = _scan(
                form, ae=ae, agency=decision.agency, today=today, routes=routes
            )
            payload = packet.model_dump_json()
            signature = _token("evidence", token, today.isoformat(), payload)
            choices = tuple(Choice() for _ in packet.items)
        elif action in {"preview", "commit", "revise"}:
            payload = form.get("packet", "")
            signature = _token("evidence", token, today.isoformat(), payload)
            if not hmac.compare_digest(
                signature.encode(), form.get("signature", "").encode()
            ):
                raise Conflict("The evidence changed or expired. Reopen source review.")
            packet = Intake.model_validate_json(payload)
            choices = tuple(Choice() for _ in packet.items)
            choices = _choices(form, packet)
            if action != "revise":
                updated = stage(
                    packet,
                    choices,
                    book=book,
                    decision=decision,
                    ae=ae,
                    run_id=run.run_id,
                    today=today,
                )
                after = review(
                    inputs, updated, ae=ae, today=today, decision_id=decision.id
                )
                changes = [
                    (old, new)
                    for old, new in zip(before["rows"], after["rows"], strict=True)
                    if old["id"] != decision.id
                    and any(old[f] != new[f] for f in ("kind", "action", "ask"))
                ]
                confirmation = _token(
                    "confirm",
                    signature,
                    updated.revision,
                    [c.model_dump(mode="json") for c in choices],
                )
                if action == "commit":
                    if not hmac.compare_digest(
                        confirmation.encode(), form.get("confirmation", "").encode()
                    ):
                        raise Conflict(
                            "These choices have not been previewed. Review the source again."
                        )
                    if (
                        _current(server, run.client_name).run_id != run.run_id
                        or today != server._utc_today()
                    ):
                        raise Conflict("The assessment changed. Reopen AE plays.")
                    store.commit_review(updated, revision=book.revision)
                    target = redirect(back + "&saved=1", code=303)
                    target.headers["Cache-Control"] = "no-store"
                    return target
        elif request.method == "POST":
            raise ValueError("Choose a review action.")
    except Conflict as exc:
        return server._no_store({"error": str(exc)}, 409)
    except (OSError, WorkstationError, KeyError):
        return server._no_store(
            {"error": "Could not verify or save this review. Reopen AE plays."}, 409
        )
    except ValidationError:
        status, error = 400, "Check the date, source label and selected fields."
    except ValueError as exc:
        status, error = (
            400,
            str(exc)
            if not str(exc).startswith("Invalid isoformat")
            else "Check the source date.",
        )
    rows = list(_rows(packet, choices, book, decision, ae, today)) if packet else []
    html = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
    response = make_response(
        render_template_string(
            html,
            back=back,
            start=start,
            bind=bind,
            packet=packet,
            rows=rows,
            routes=routes,
            payload=payload,
            signature=signature,
            confirmation=confirmation,
            changes=changes,
            current=before["selected"],
            proposed=after["selected"] if after else None,
            today=today.isoformat(),
            error=error,
            approved=sum(c.verdict == "approve" for c in choices),
            rejected=sum(c.verdict == "reject" for c in choices),
            pending=sum(not r["mark"] for r in rows),
        ),
        status,
    )
    response.headers.update(
        {
            "Cache-Control": "no-store",
            "Referrer-Policy": "same-origin",
            "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
        }
    )
    return response
