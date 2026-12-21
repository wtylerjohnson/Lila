"""Loopback-only trial of the real pursuit forms, with one disposable review store."""

from datetime import UTC, date, datetime
from ipaddress import ip_address
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.parse import urlsplit
from weakref import finalize

from flask import Flask, jsonify, redirect, request, url_for
from werkzeug.serving import WSGIRequestHandler

from agents.assess.contracts import AssessScope
from agents.leadgen.pursuit_meetings import meetings
from agents.leadgen.pursuit_memory import Conflict, Store
from tools.artifacts import atomic_write_json
from tools.pursuit_trial import AE, CLIENT, RUN_ID, scenario
from ui.pursuits import handle


class _LocalHandler(WSGIRequestHandler):
    def log_request(self, code="-", size="-"):
        # The default access log includes seller names and decision IDs in URLs.
        self.log("info", "Trial response %s", code)


class _TrialApp(Flask):
    def run(self, *args, **kwargs):
        super().run(*args, request_handler=_LocalHandler, **kwargs)


class _Trial:
    trial = True

    def __init__(self, today, review_dir):
        # Keep the clock fixed for the lifetime of this synthetic session.
        self.day = today
        self._run = SimpleNamespace(
            client_name=CLIENT, run_id=RUN_ID, scope=AssessScope()
        )
        self.REVIEW_DIR = review_dir
        self.rows, book = scenario(today)
        self.store = Store(self.REVIEW_DIR, self._run)
        atomic_write_json(self.store.path, book.model_dump(mode="json"))

    def current(self, client):
        if client != CLIENT:
            raise Conflict("Only the trial client is available.")
        return self._run

    def decisions(self, run, *, today):
        if run is not self._run or today != self.day:
            raise Conflict("Reopen the trial.")
        return self.rows

    def _utc_today(self):
        return self.day

    @staticmethod
    def _signal_board_editor_host_is_loopback():
        try:
            host = urlsplit(f"//{request.host}").hostname
            return ip_address(request.remote_addr).is_loopback and (
                host == "localhost" or ip_address(host).is_loopback
            )
        except ValueError:
            return False

    @staticmethod
    def _no_store(payload, status=200):
        return jsonify(payload), status


def create_app(today: date | None = None) -> Flask:
    app = _TrialApp(__name__, static_folder=None)
    app.config.update(DEBUG=False, MAX_CONTENT_LENGTH=600_000)
    app.jinja_env.globals["trial"] = True
    directory = TemporaryDirectory(prefix="lila-trial-")
    finalize(app, directory.cleanup)
    server = _Trial(today or datetime.now(UTC).date(), directory.name)

    @app.before_request
    def local_only():
        if not server._signal_board_editor_host_is_loopback():
            return server._no_store({"error": "Local review only."}, 403)

    @app.after_request
    def private(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.get("/")
    def index():
        context = {
            "client_name": CLIENT,
            "ae": AE,
            "run_id": RUN_ID,
            "decision_id": server.rows[0].id,
        }
        current = meetings(server.store.read(), ae=AE, today=server.day)
        if not current:
            # The seller may have withdrawn the meeting on the feedback page.
            return redirect(url_for("pursuits", **context))
        return redirect(url_for("pursuit_meeting", **context, meeting_id=current[0].id))

    @app.route("/pursuits", methods=["GET", "POST"])
    def pursuits():
        return handle(server)

    @app.route("/pursuits/intake", methods=["GET", "POST"])
    def pursuit_intake():
        return handle(server, intake=True)

    @app.route("/pursuits/meeting", methods=["GET", "POST"])
    def pursuit_meeting():
        return handle(server, meeting=True)

    return app
