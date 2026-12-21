"""Prepare one meeting and save one seller-confirmed outcome at a time."""

from datetime import date
from pathlib import Path

from flask import make_response, redirect, render_template_string, request, url_for
from pydantic import ValidationError

from agents.leadgen.pursuit_debrief import (
    RESULTS,
    answers,
    open_followups,
    record_answer,
)
from agents.leadgen.pursuit_meetings import brief
from agents.leadgen.pursuit_memory import Conflict
from agents.workstations import WorkstationError
from ui.pursuits import _current


def meeting_page(
    server, run, inputs, choice, book, store, ae, today, meeting_id, *, topic_token
):
    params = {
        "client_name": run.client_name,
        "ae": ae,
        "decision_id": choice.id,
        "run_id": run.run_id,
        "meeting_id": meeting_id,
    }
    back = url_for(
        "pursuits", client_name=run.client_name, ae=ae, decision_id=choice.id
    )
    status, error = 200, ""
    form = request.form
    try:
        plan = brief(inputs, book, ae=ae, today=today, meeting_id=meeting_id)
    except (Conflict, ValueError) as exc:
        return server._no_store({"error": str(exc)}, 409)
    if request.method == "POST":
        try:
            if form.get("action") != "answer" or set(form) - set(params) - {
                "token",
                "revision",
                "action",
                "topic_id",
                "kind",
                "note",
                "follow_up",
                "due_on",
            }:
                raise ValueError("Use the answer form for one meeting question.")
            due = form.get("due_on", "")
            updated = record_answer(
                inputs,
                book,
                ae=ae,
                today=today,
                meeting_id=meeting_id,
                decision_id=form.get("topic_id", ""),
                run_id=run.run_id,
                kind=form.get("kind", ""),
                note=form.get("note", ""),
                follow_up=form.get("follow_up", ""),
                due_on=date.fromisoformat(due) if due else None,
            )
            if (
                _current(server, run.client_name).run_id != run.run_id
                or today != server._utc_today()
            ):
                raise Conflict("The assessment or date changed. Reopen the brief.")
            store.commit_result(updated, revision=book.revision)
            target = redirect(
                url_for(
                    "pursuit_meeting",
                    **params,
                    saved=form["topic_id"],
                    _anchor="answers",
                ),
                code=303,
            )
            target.headers["Cache-Control"] = "no-store"
            return target
        except Conflict as exc:
            return server._no_store({"error": str(exc)}, 409)
        except (OSError, WorkstationError, KeyError):
            return server._no_store(
                {"error": "Unable to verify or save this answer. Reopen AE plays."}, 409
            )
        except ValidationError:
            status, error = 400, "Check the answer, follow-up and date."
        except ValueError as exc:
            status, error = (
                400,
                "Check the due date."
                if str(exc).startswith("Invalid isoformat")
                else str(exc),
            )
    saved = answers(book, ae=ae, today=today, meeting_id=meeting_id)
    remaining = [t for t in plan.agenda if t.decision.id not in saved]
    titles = {d.id: d.title for d in inputs}
    tasks = {t.answer.id: t for t in open_followups(inputs, book, ae=ae, today=today)}
    completed = {e.done_for for e in book.current(today) if e.done_for}
    response = make_response(
        render_template_string(
            Path(__file__).with_suffix(".html").read_text(encoding="utf-8"),
            bind=dict(**params, revision=book.revision),
            topic_token=topic_token,
            tasks=tasks,
            elapsed=plan.meeting.day < today,
            back=back,
            trial=getattr(server, "trial", False),
            remaining=remaining,
            held=[h for h in plan.held if h.decision.id not in saved],
            meeting=plan.meeting,
            saved=saved,
            titles=titles,
            completed=completed,
            choices=RESULTS,
            can_answer=today >= plan.meeting.day,
            error=error,
            just_saved=request.args.get("saved") in saved and not error,
            values=form if error else {},
        ),
        status,
    )
    response.headers.update(
        {
            "Cache-Control": "no-store",
            "Referrer-Policy": "same-origin",
            "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
        }
    )
    return response
