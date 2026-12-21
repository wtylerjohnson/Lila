"""Local AE review. Current Assess and exact workstation are the only inputs."""

from __future__ import annotations

import hmac
import secrets
from pathlib import Path

from flask import make_response, redirect, render_template_string, request, url_for
from pydantic import ValidationError

from agents.assess.contracts import AssessRun
from agents.assess.ledger import _scope_designator
from agents.leadgen.pursuit_inputs import decisions
from agents.leadgen.pursuit_memory import KINDS, Conflict, Observation, Store
from agents.leadgen.pursuit_plays import review
from agents.workstations import WorkstationError

_SECRET = secrets.token_bytes(32)


def _token(*fields):
    import json

    return hmac.digest(_SECRET, json.dumps(fields).encode(), "sha256").hex()


def _current(server, client):
    slug = server._slugify(client)
    if not slug:
        raise Conflict("Select a client with a current assessment.")
    exact, catalog = server._workstation_catalog_for_slug(slug)
    if exact != client:
        raise Conflict("Client identity changed. Reopen the workstation.")
    snapshot = server._assess_ledger_snapshot(client, include_run=True)
    if not snapshot.get("exists") or snapshot.get("state") != "current":
        raise Conflict("Refresh the current assessment before reviewing plays.")
    run = AssessRun.model_validate(snapshot["run"])
    owners = [w for w in catalog.workstations if w.is_legacy_current]
    if (
        run.client_name != exact
        or run.run_id != snapshot["run_id"]
        or len(owners) != 1
        or owners[0].ref.id != _scope_designator(run.scope)
        or owners[0].sweep_status != "current"
        or owners[0].phase not in {"assess", "produce", "target"}
    ):
        raise Conflict("This assessment does not belong to the current workstation.")
    return run


def handle(server, *, intake=False):
    if not server._signal_board_editor_host_is_loopback():
        return server._no_store({"error": "Local review only."}, 403)
    post = request.method == "POST"
    if post:
        limit = 600_000 if intake else 16_384
        if request.content_length is None or request.content_length > limit:
            return server._no_store({"error": "Feedback form too large."}, 413)
        origin = request.headers.get("Origin")
        if (
            origin and origin.rstrip("/") != request.host_url.rstrip("/")
        ) or request.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
            return server._no_store({"error": "Open the local review page."}, 403)
    form = request.form if post else request.args
    client = form.get("client_name", "")
    ae = " ".join(form.get("ae", "").split())
    selected = form.get("decision_id", "")
    run_id = form.get("run_id", "")
    revision = form.get("revision", "")
    if (
        len(ae) > 120
        or len(client) > 300
        or ((intake or post) and not (ae and selected and run_id))
    ):
        return server._no_store(
            {"error": "Select a client, AE and current decision."}, 400
        )
    form_key = ("intake",) if intake else ()
    if post and not hmac.compare_digest(
        form.get("token", "").encode(),
        _token(*form_key, client, ae, selected, run_id, revision).encode(),
    ):
        return server._no_store({"error": "This form expired. Reload AE plays."}, 403)
    try:
        run = _current(server, client)
        if run_id and run_id != run.run_id:
            raise Conflict("The assessment changed. Reopen AE plays from the client.")
        today = server._utc_today()
        inputs = decisions(run, today=today)
        choice = (
            next((d for d in inputs if d.id == selected), None)
            if selected
            else next(iter(inputs), None)
        )
        if selected and not choice:
            raise Conflict("This pursuit is no longer in the assessment.")
        store = Store(server.REVIEW_DIR, run)
        book = store.read()
        if not ae and choice:
            assignments = [
                e
                for e in book.current(today)
                if e.kind == "assign" and e.decision_id == choice.id
            ]
            if assignments:
                ae = max(reversed(assignments), key=lambda e: e.observed_on).ae
        context = review(inputs, book, ae=ae, today=today, decision_id=selected)
        if _current(server, client).run_id != run.run_id:
            raise Conflict("The assessment changed. Reload AE plays.")
    except Conflict as exc:
        return server._no_store({"error": str(exc)}, 409)
    except (ValueError, WorkstationError, OSError, KeyError):
        return server._no_store(
            {
                "error": "Unable to verify this assessment or its feedback. Check the saved inputs."
            },
            409,
        )

    if intake:
        from ui.pursuit_intake import intake_page

        if post and revision != book.revision:
            return server._no_store(
                {"error": "Feedback changed. Reopen the source review."}, 409
            )
        return intake_page(
            server,
            run,
            inputs,
            choice,
            book,
            store,
            ae,
            today,
            context,
            token=_token("intake", client, ae, selected, run.run_id, book.revision),
        )

    error, status = "", 200
    if post:
        try:
            raw = {k: form[k] for k in Observation.model_fields if form.get(k)}
            observation = Observation.model_validate(raw)
            store.append(
                observation, ae=ae, decision=choice, today=today, revision=revision
            )
            response = redirect(
                url_for(
                    "pursuits", client_name=client, ae=ae, decision_id=selected, saved=1
                ),
                code=303,
            )
            response.headers["Cache-Control"] = "no-store"
            return response
        except Conflict as exc:
            error, status = str(exc), 409
        except ValidationError:
            error, status = "Check the feedback type, source, details and dates.", 400
        except ValueError as exc:
            error, status = str(exc), 400
        except OSError:
            error, status = "Could not save feedback. Check the review folder.", 503

    template = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
    response = make_response(
        render_template_string(
            template,
            **context,
            kinds=KINDS,
            ae=ae,
            client_name=client,
            run_id=run.run_id,
            token=_token(
                client, ae, choice.id if choice else "", run.run_id, book.revision
            ),
            today=today.isoformat(),
            saved=not post and form.get("saved") == "1",
            error=error,
        ),
        status,
    )
    response.headers.update(
        {
            "Cache-Control": "no-store",
            "Referrer-Policy": "same-origin",
            "X-Frame-Options": "DENY",
        }
    )
    return response
