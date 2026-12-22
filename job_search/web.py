from html import escape
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from pathlib import Path
import re
import secrets
import sqlite3
from urllib.parse import parse_qs, urlencode, urlsplit

from . import views
from .applications import (add_followup, complete_followup, create_draft, export_draft, get_cv, get_draft,
                           list_drafts, list_followups, review_draft, save_cv, upcoming)
from .coverage import board_alert_links, import_jsonld, jobops_rows, remote_preview
from .db import Store
from .discovery import Scan, Source, fetch_source
from .fit_worker import FitWorker, fit_scores, get_fit, get_profile, queue_fit, save_profile, set_override
from .greenhouse import SourceError, fetch_board
from .matching import assess, duplicate_suggestions
from .models import FIT_LABELS, JOB_TYPES, Posting
from .monitor import PushError, publish_test, run_cycle, scan_sources, worker_lock
from .pilot import log_sample, pilot_summary, start_pilot


MAX_FORM_SIZE = 1_250_000
JOB_PATH = re.compile(r"/jobs/([1-9][0-9]{0,17})(?:/(stage|archive|fit|fit-override|draft|followups))?")
DRAFT_ACTION = re.compile(r"/jobs/([1-9][0-9]{0,17})/drafts/([1-9][0-9]{0,17})/(review|export)")
FOLLOWUP_ACTION = re.compile(r"/jobs/([1-9][0-9]{0,17})/followups/([1-9][0-9]{0,17})/complete")
SOURCE_SCAN_PATH = re.compile(r"/sources/([1-9][0-9]{0,17})/scan")
SEARCH_DELETE_PATH = re.compile(r"/searches/([1-9][0-9]{0,17})/delete")
CSS = Path(__file__).with_name("assets") / "style.css"


class DashboardServer(ThreadingHTTPServer):
    def __init__(self, store: Store, port: int):
        super().__init__(("127.0.0.1", port), DashboardHandler)
        self.store = store
        self.token = secrets.token_hex(32)
        self.hosts = {f"127.0.0.1:{self.server_port}", f"localhost:{self.server_port}"}
        if self.server_port == 80:
            self.hosts.update({"127.0.0.1", "localhost"})
        self.fit_worker = FitWorker(store)

    def server_close(self):
        self.fit_worker.close()
        super().server_close()


class DashboardHandler(BaseHTTPRequestHandler):
    server: DashboardServer

    def setup(self):
        self.request.settimeout(20)
        super().setup()

    def log_message(self, fmt, *args):
        # The inbox search and pasted job details stay out of the request log.
        return

    def _send(self, status, body=b"", *, media="text/html; charset=utf-8", location=None, download=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'self'; form-action 'self'; "
                         "base-uri 'none'; frame-ancestors 'none'")
        if location is not None:
            self.send_header("Location", location)
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status, message):
        self._send(status, views.layout(HTTPStatus(status).phrase, f"""
<div class="page-heading"><h1>{HTTPStatus(status).phrase}</h1></div>
<p>{escape(message)}</p><a class="back" href="/">← Workspace</a>"""))

    def _check_host(self, drain=False):
        if len(self.headers.get_all("Host", [])) != 1 or self.headers["Host"].lower() not in self.server.hosts:
            if drain:
                self._discard_small_body()
            self._error(421, "Use the local workspace address shown at startup.")
            return False
        return True

    def do_GET(self):
        if not self._check_host():
            return
        store, token = self.server.store, self.server.token
        try:
            address = urlsplit(self.path)
            query = parse_qs(address.query, max_num_fields=20)
            if address.path == "/":
                view = query.get("view", ["inbox"])[0]
                if view not in views.VIEWS:
                    view = "inbox"
                search = query.get("q", [""])[0][:200]
                kind = query.get("type", ["all"])[0]
                fit = query.get("fit", ["all"])[0]
                searches = store.list_searches()
                saved_id = query.get("saved", [""])[0]
                saved = next((item for item in searches if str(item["id"]) == saved_id), None)
                if saved:
                    search, kind, fit = saved["keywords"], saved["job_type"], saved["fit"]
                kind = kind if kind in JOB_TYPES else "all"
                fit = fit if fit in FIT_LABELS else "all"
                imported = query.get("imported", [""])[0]
                notice = f"Board imported. {imported} postings processed." if imported.isascii() and imported.isdecimal() else ""
                jobs = store.list_jobs(include_archived=True)
                preferences = store.get_preferences()
                ranked = query.get("order", [""])[0] == "fit"
                if ranked:
                    scores = fit_scores(store, jobs)
                    order = {"match": 0, "review": 1, "exclude": 2}
                    jobs.sort(key=lambda job: (order[assess(job, preferences).status], -scores.get(job["id"], -1)))
                self._send(200, views.workspace(jobs, token, preferences, searches, view, search, notice, kind, fit,
                                                query.get("url", [""])[0][:4096], ranked))
            elif address.path == "/assets/style.css":
                self._send(200, CSS.read_bytes(), media="text/css; charset=utf-8")
            elif address.path == "/health":
                self._send(200, '{"status":"ok"}', media="application/json")
            elif address.path == "/settings":
                self._send(200, views.settings(store.get_preferences(), token, "saved" in query))
            elif address.path == "/fit-profile":
                self._send(200, views.fit_profile(get_profile(store), token, "saved" in query))
            elif address.path == "/cv":
                self._send(200, views.cv_profile(get_cv(store), token, "saved" in query))
            elif address.path == "/actions":
                self._send(200, views.application_actions(upcoming(store)))
            elif address.path == "/pilot":
                self._send(200, views.pilot(pilot_summary(store), token, "saved" in query))
            elif address.path == "/sources":
                checked = query.get("checked", [""])[0]
                notice = f"Checked {checked} board(s). See the status for each source." if checked.isascii() and checked.isdecimal() else ""
                self._send(200, views.source_registry(store.list_sources(), token, notice))
            elif address.path == "/imports":
                self._send(200, views.imports(token))
            elif address.path == "/monitor":
                notice = {"saved": "Monitoring settings saved.", "ran": "Check requested. See worker activity.",
                          "tested": "ntfy accepted the test. Check your phone."}.get(query.get("notice", [""])[0], "")
                self._send(200, views.monitoring(store.monitor_settings(), store.recent_cycles(), store.outbox(),
                                                 token, notice))
            elif match := JOB_PATH.fullmatch(address.path):
                job_id = int(match[1])
                job = store.get_job(job_id) if not match[2] else None
                if job is None:
                    if not match[2] and (target := store.redirected_job_id(job_id)):
                        draft = query.get("draft", [""])[0]
                        suffix = "?" + urlencode({"draft": draft}) if draft else ""
                        self._send(308, location=f"/jobs/{target}{suffix}")
                        return
                    self._error(404, "Job not found.")
                    return
                draft = query.get("draft", [""])[0]
                draft_id = int(draft) if draft.isascii() and draft.isdecimal() and len(draft) <= 18 else None
                current_draft = get_draft(store, job_id, draft_id)
                if draft_id is not None and current_draft is None:
                    self._error(404, "Application draft not found.")
                    return
                self._send(200, views.job_detail(job, store.stage_history(job_id), token, store.get_preferences(),
                                               store.job_sources(job_id), duplicate_suggestions(job, store.employer_jobs(job)),
                                               get_fit(store, job_id), current_draft, list_drafts(store, job_id),
                                               list_followups(store, job_id)))
            else:
                self._error(404, "Page not found.")
        except ValueError:
            self._error(400, "Invalid workspace address.")
        except (OSError, sqlite3.Error):
            logging.exception("Could not read the workspace")
            self._error(500, "The workspace could not be read. Check the app console.")

    def _form(self):
        if self.headers.get_content_type() != "application/x-www-form-urlencoded":
            raise ValueError("Use a workspace form to submit these details.")
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or self.headers.get("Transfer-Encoding"):
            raise ValueError("Invalid form length.")
        length = int(lengths[0])
        if not 0 < length <= MAX_FORM_SIZE:
            raise ValueError("The form is empty or too large.")
        body = self.rfile.read(length).decode("utf-8")
        values = parse_qs(body, keep_blank_values=True, max_num_fields=20, encoding="utf-8", errors="strict")
        if any(len(items) != 1 for items in values.values()):
            raise ValueError("The form contains repeated values.")
        return {key: items[0] for key, items in values.items()}

    def _discard_small_body(self):
        # Windows can reset the connection when closing it with unread form bytes.
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if 0 < length <= 8192 and not self.headers.get("Transfer-Encoding"):
                self.rfile.read(length)
        except (TimeoutError, OSError, ValueError):
            pass

    def do_POST(self):
        if not self._check_host(drain=True):
            return
        origin = self.headers.get("Origin")
        if origin is not None and origin != "http://" + self.headers["Host"].lower():
            self._discard_small_body()
            self._error(403, "Submit the form from the local workspace.")
            return
        try:
            fields = self._form()
            if not secrets.compare_digest(fields.pop("csrf_token", "").encode(), self.server.token.encode()):
                self._error(403, "Reload the workspace before submitting the form.")
                return
            path = urlsplit(self.path).path
            if (draft_action := DRAFT_ACTION.fullmatch(path)) and draft_action[3] == "export":
                job_id, draft_id = int(draft_action[1]), int(draft_action[2])
                cv = fields.get("format") == "cv"
                self._send(200, export_draft(self.server.store, job_id, draft_id, cv_only=cv),
                           media="text/plain; charset=utf-8" if cv else "text/markdown; charset=utf-8",
                           download=f"job-{job_id}-draft-{draft_id}" + ("-cv.txt" if cv else ".md"))
                return
            if path == "/imports/mail":
                self._send(200, views.imports(self.server.token, mail_links=board_alert_links(fields.get("content", ""))))
                return
            if path == "/imports/remote":
                self._send(200, views.imports(self.server.token, remote=remote_preview()))
                return
            destination = self._apply_form(path, fields)
            self._send(303, location=destination)
        except ValueError as error:
            self._error(400, str(error))
        except LookupError as error:
            self._error(404, str(error))
        except (SourceError, PushError) as error:
            self._error(502, str(error))
        except TimeoutError:
            self._error(408, "The form took too long to arrive.")
        except (OSError, sqlite3.Error):
            logging.exception("Could not update the workspace")
            self._error(500, "The change could not be saved. Check the app console.")

    def _apply_form(self, path, fields):
        store = self.server.store
        if path == "/cv":
            save_cv(store, fields.get("original", ""))
            return "/cv?saved=1"
        if path == "/pilot/start":
            start_pilot(store)
            return "/pilot"
        if path == "/pilot/sample":
            log_sample(store, fields.get("kind", ""), fields.get("result", ""), fields.get("minutes") or None)
            return "/pilot?saved=1"
        if draft := DRAFT_ACTION.fullmatch(path):
            job_id, draft_id = int(draft[1]), int(draft[2])
            review_draft(store, job_id, draft_id)
            return f"/jobs/{job_id}?draft={draft_id}#application-draft"
        if followup := FOLLOWUP_ACTION.fullmatch(path):
            job_id = int(followup[1])
            complete_followup(store, job_id, int(followup[2]))
            return f"/jobs/{job_id}#follow-ups"
        if path == "/monitor/settings":
            current = store.monitor_settings()
            topic = fields.get("topic", "").strip() or current["topic"]
            if not topic:
                topic = "job-alerts-" + secrets.token_hex(19)
            enabled = fields.get("enabled") in {"1", "on"}
            try:
                interval = int(fields.get("interval_minutes", current["interval_minutes"]))
            except ValueError as error:
                raise ValueError("Choose a scan interval from 5 to 240 minutes.") from error
            store.configure_monitor(topic, enabled, interval)
            return "/monitor?notice=saved"
        if path == "/monitor/run":
            if not store.monitor_settings()["enabled"]:
                raise ValueError("Enable monitoring before running a worker check.")
            run_cycle(store, force=True)
            return "/monitor?notice=ran"
        if path == "/monitor/test":
            publish_test(store)
            return "/monitor?notice=tested"
        if path in {"/imports/jsonld", "/imports/jobops"}:
            content = fields.get("content", "")
            if path == "/imports/jobops":
                try:
                    postings = jobops_rows(json.loads(content))
                except json.JSONDecodeError as error:
                    raise ValueError("Paste a valid JSON response from JobOps.") from error
            else:
                postings = import_jsonld(fields.get("url", "").strip(), content)
            return "/?" + urlencode({"imported": len(store.save_postings(postings))})
        if path == "/jobs":
            posting = Posting(**{name: fields.get(name, "") for name in
                                ("title", "company", "url", "location", "description")})
            return f"/jobs/{store.save_posting(posting)}"
        if path == "/sources/greenhouse":
            source = Source("greenhouse", fields.get("token", ""), fields.get("company", "")).validated()
            with worker_lock(store.path) as acquired:
                if not acquired:
                    raise ValueError("A board scan is already running.")
                source_id = store.save_source(source)
                postings = fetch_board(source.token, source.company)
                store.record_scan(source_id, Scan(postings, False, "Legacy import. Scan again from Sources to check completeness."))
            return "/?" + urlencode({"imported": len(postings)})
        if path == "/sources":
            store.save_source(Source(fields.get("provider", ""), fields.get("token", ""), fields.get("company", "")))
            return "/sources"
        source_match = SOURCE_SCAN_PATH.fullmatch(path)
        if path == "/sources/scan" or source_match:
            ids = [int(source_match[1])] if source_match else [item["id"] for item in store.list_sources()]
            with worker_lock(store.path) as acquired:
                if not acquired:
                    raise ValueError("A board scan is already running.")
                list(scan_sources(store, ids, fetch_source))
            return f"/sources?checked={len(ids)}"
        if path == "/searches":
            search_id = store.save_search(fields.get("name", ""), fields.get("keywords", ""),
                                          fields.get("job_type", "all"), fields.get("fit", "all"))
            return f"/?saved={search_id}"
        if delete := SEARCH_DELETE_PATH.fullmatch(path):
            store.delete_search(int(delete[1]))
            return "/"
        if path == "/settings":
            try:
                max_years = int(fields.get("max_years", ""))
            except ValueError as error:
                raise ValueError("Enter an experience target from 0 to 30 years.") from error
            store.save_preferences(fields.get("roles", ""), fields.get("locations", ""), max_years)
            return "/settings?saved=1"
        if path == "/fit-profile":
            save_profile(store, fields.get("facts", ""), fields.get("model", ""))
            return "/fit-profile?saved=1"
        match = JOB_PATH.fullmatch(path)
        if match and match[2]:
            job_id = int(match[1])
            if match[2] == "stage":
                store.set_stage(job_id, fields.get("stage", ""), fields.get("note", ""))
            elif match[2] == "fit":
                queue_fit(store, job_id, force=fields.get("force") == "1")
                self.server.fit_worker.wake()
            elif match[2] == "fit-override":
                set_override(store, job_id, fields.get("label", ""), fields.get("note", ""))
            elif match[2] == "draft":
                draft_id = create_draft(store, job_id)
                return f"/jobs/{job_id}?draft={draft_id}#application-draft"
            elif match[2] == "followups":
                add_followup(store, job_id, fields.get("due", ""), fields.get("note", ""))
                return f"/jobs/{job_id}#follow-ups"
            else:
                archived = fields.get("archived")
                if archived not in {"0", "1"}:
                    raise ValueError("Choose whether to archive or restore the job.")
                store.set_archived(job_id, archived == "1")
            return f"/jobs/{job_id}"
        raise LookupError("Page not found.")

def create_server(store, port=0):
    return DashboardServer(store, port)
