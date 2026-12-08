import json
import logging
import secrets
import sqlite3
from threading import Event, Thread

from .db import timestamp
from .fit import MAX_PROFILE, MODELS, FitError, OllamaClient, context_key, validate_report
from .models import FIT_LABELS
from .monitor import worker_lock


def _profile(db):
    return dict(db.execute("SELECT facts, model FROM fit_profile WHERE id = 1").fetchone())


def get_profile(store):
    with store._connect() as db:
        return _profile(db)


def save_profile(store, facts, model):
    facts = facts.strip()
    if len(facts) > MAX_PROFILE:
        raise ValueError(f"Keep profile facts to {MAX_PROFILE:,} characters.")
    if model not in MODELS:
        raise ValueError("Choose one of the supported local models.")
    with store._connect() as db:
        db.execute("UPDATE fit_profile SET facts = ?, model = ? WHERE id = 1", (facts, model))


def _job(db, job_id):
    row = db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return dict(row) if row else None


def queue_fit(store, job_id, force=False):
    with store._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        job = _job(db, job_id)
        if job is None:
            raise LookupError("Job not found.")
        profile = _profile(db)
        if not profile["facts"]:
            raise ValueError("Add your profile facts before requesting a fit report.")
        key = context_key(job, profile)
        db.execute("""
            INSERT INTO fit_requests(job_id, generation, input_key, status, requested_at, force)
            VALUES (?, ?, ?, 'pending', ?, ?)
            ON CONFLICT(job_id) DO UPDATE SET generation = excluded.generation, input_key = excluded.input_key,
                status = 'pending', requested_at = excluded.requested_at, force = excluded.force, digest = '', error = ''
            WHERE fit_requests.input_key != excluded.input_key OR fit_requests.status NOT IN ('pending', 'running')
        """, (job_id, secrets.token_hex(16), key, timestamp(), int(force)))


def set_override(store, job_id, label, note):
    note = note.strip()
    if label not in {"", *FIT_LABELS} or len(note) > 600:
        raise ValueError("Choose a fit label and keep the correction under 600 characters.")
    with store._connect() as db:
        if not _job(db, job_id):
            raise LookupError("Job not found.")
        if not label and not note:
            db.execute("DELETE FROM fit_overrides WHERE job_id = ?", (job_id,))
        else:
            db.execute("""INSERT INTO fit_overrides(job_id, label, note) VALUES (?, ?, ?)
                          ON CONFLICT(job_id) DO UPDATE SET label = excluded.label, note = excluded.note""",
                       (job_id, label, note))


def get_fit(store, job_id):
    with store._connect() as db:
        job, profile = _job(db, job_id), _profile(db)
        if job is None:
            return None
        request = db.execute("SELECT * FROM fit_requests WHERE job_id = ?", (job_id,)).fetchone()
        override = db.execute("SELECT label, note FROM fit_overrides WHERE job_id = ?", (job_id,)).fetchone()
        summary = dict(request) if request and request["input_key"] == context_key(job, profile) else None
        if not summary and not override:
            return None
        summary = summary or {"status": "idle", "error": "", "digest": ""}
        result = db.execute("""SELECT report FROM fit_results WHERE job_id = ? AND input_key = ? AND digest = ?""",
                            (job_id, summary.get("input_key", ""), summary["digest"])).fetchone()
        return {**summary, "report": json.loads(result[0]) if result else None, "model": profile["model"],
                "override": dict(override) if override else None}


def fit_scores(store, jobs):
    with store._connect() as db:
        profile = _profile(db)
        analyses = {row["job_id"]: row for row in db.execute("""
            SELECT r.job_id, r.input_key, result.report FROM fit_requests r JOIN fit_results result
            ON result.job_id = r.job_id AND result.input_key = r.input_key AND result.digest = r.digest
            WHERE r.status = 'complete'
        """)}
        return {job["id"]: len(json.loads(row["report"])["matches"]) for job in jobs
                if (row := analyses.get(job["id"])) and row["input_key"] == context_key(job, profile)}


def _claim(store):
    with store._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        pending = db.execute("""
            SELECT * FROM fit_requests WHERE status IN ('pending', 'running')
            ORDER BY requested_at, job_id LIMIT 1
        """).fetchone()
        if pending is None:
            return None
        db.execute("UPDATE fit_requests SET status = 'running' WHERE job_id = ?", (pending["job_id"],))
        return dict(pending), _job(db, pending["job_id"]), _profile(db)


def _finish(store, request, status, digest="", error="", report=None, model=""):
    job_id, generation, key = (request[field] for field in ("job_id", "generation", "input_key"))
    with store._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute("SELECT generation FROM fit_requests WHERE job_id = ?", (job_id,)).fetchone()
        if not current or current["generation"] != generation:
            return
        job, profile = _job(db, job_id), _profile(db)
        if job is None or context_key(job, profile) != key:
            db.execute("UPDATE fit_requests SET status = 'failed', error = ? WHERE job_id = ?",
                       ("Posting or profile changed. Request a fresh analysis.", job_id))
            return
        if report is not None:
            db.execute("""INSERT OR REPLACE INTO fit_results(job_id, input_key, digest, model, report, created_at)
                          VALUES (?, ?, ?, ?, ?, ?)""", (job_id, key, digest, model, json.dumps(report), timestamp()))
            db.execute("""DELETE FROM fit_results WHERE job_id = ? AND rowid NOT IN
                          (SELECT rowid FROM fit_results WHERE job_id = ? ORDER BY rowid DESC LIMIT 5)""",
                       (job_id, job_id))
        db.execute("UPDATE fit_requests SET status = ?, digest = ?, error = ? WHERE job_id = ?",
                   (status, digest, error, job_id))


def process_fit(store, client=None):
    with worker_lock(store.path, "fit") as acquired:
        if not acquired:
            return False
        work = _claim(store)
        if work is None:
            return False
        request, job, profile = work
        if job is None or context_key(job, profile) != request["input_key"]:
            _finish(store, request, "failed", error="Posting or profile changed. Request a fresh analysis.")
            return True
        client = client or OllamaClient()
        model = profile["model"]
        try:
            digest = client.digest(model)
            with store._connect() as db:
                cached = db.execute("""SELECT 1 FROM fit_results WHERE job_id = ? AND input_key = ? AND digest = ?""",
                                    (job["id"], request["input_key"], digest)).fetchone()
            report = None
            if not cached or request["force"]:
                report = validate_report(client.analyze(model, job, profile["facts"]), job, profile["facts"])
                if client.digest(model) != digest:
                    raise FitError("The local model changed during the request. Analyze the job again.")
            _finish(store, request, "complete", digest=digest, report=report, model=model)
        except FitError as error:
            _finish(store, request, "failed", error=str(error))
        return True


class FitWorker:
    def __init__(self, store):
        self.store = store
        self._signal = Event()
        self._stop = Event()
        self._thread = Thread(target=self._run, name="job-search-fit", daemon=True)
        self._thread.start()

    def wake(self):
        self._signal.set()

    def close(self):
        self._stop.set()
        self._signal.set()
        self._thread.join(timeout=0.4)

    def _run(self):
        while not self._stop.is_set():
            try:
                if process_fit(self.store):
                    continue
            except (OSError, RuntimeError, sqlite3.Error):
                logging.exception("Local fit worker failed")
            self._signal.wait(timeout=2)
            self._signal.clear()
