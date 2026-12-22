from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import re
import sqlite3

from .discovery import STARTER_SOURCES, Scan, Source
from .fit import DEFAULT_MODEL
from .identity_migration import IDENTITY_SCHEMA, migrate_official_identities
from .matching import assess, description_priority, remote_source_scope
from .models import FIT_LABELS, JOB_TYPES, Posting, STAGES, job_kind


APP_ID = 0x4A534541
SCHEMA_VERSION = 8
URL_ALIAS = "@url"
DEFAULT_ROLES = "Software engineering, AI/ML, Data"
DEFAULT_LOCATIONS = "India, Remote open to India"
VERIFYING_SOURCE_DROP = "Verifying an unusually large drop in the number of postings."
SCHEMA = """
CREATE TABLE jobs (
    id INTEGER PRIMARY KEY,
    identity TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    company TEXT NOT NULL,
    url TEXT NOT NULL,
    location TEXT NOT NULL,
    description TEXT NOT NULL,
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    posted_at TEXT NOT NULL,
    deadline TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    stage TEXT NOT NULL DEFAULT 'new',
    archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1))
);
CREATE TABLE stage_events (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    stage TEXT NOT NULL,
    note TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX stage_events_by_job ON stage_events(job_id, id);
CREATE TABLE posting_aliases (
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    PRIMARY KEY (source, external_id)
);
CREATE TABLE preferences (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    roles TEXT NOT NULL,
    locations TEXT NOT NULL,
    max_years INTEGER NOT NULL CHECK (max_years BETWEEN 0 AND 30)
);
"""
DISCOVERY_SCHEMA = """
ALTER TABLE jobs ADD COLUMN job_type TEXT NOT NULL DEFAULT 'unknown';
CREATE TABLE sources (
    id INTEGER PRIMARY KEY,
    provider TEXT NOT NULL,
    token TEXT NOT NULL,
    company TEXT NOT NULL,
    UNIQUE(provider, token)
);
CREATE TABLE source_runs (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    status TEXT NOT NULL CHECK (status IN ('complete', 'partial', 'failed')),
    count INTEGER NOT NULL,
    message TEXT NOT NULL,
    checked_at TEXT NOT NULL
);
CREATE INDEX source_runs_by_source ON source_runs(source_id, id);
CREATE TABLE source_jobs (
    source_id INTEGER NOT NULL REFERENCES sources(id),
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    external_id TEXT NOT NULL,
    url TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    misses INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (source_id, job_id)
);
CREATE INDEX observations_by_job ON source_jobs(job_id, misses);
CREATE TABLE saved_searches (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    keywords TEXT NOT NULL,
    job_type TEXT NOT NULL,
    fit TEXT NOT NULL
);
"""
MONITOR_SCHEMA = """
CREATE TABLE monitor_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    topic TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
    interval_minutes INTEGER NOT NULL DEFAULT 5 CHECK (interval_minutes BETWEEN 5 AND 240)
);
INSERT INTO monitor_settings(id) VALUES (1);
CREATE TABLE alert_baselines (
    source_id INTEGER PRIMARY KEY REFERENCES sources(id)
);
CREATE TABLE alert_outbox (
    job_id INTEGER PRIMARY KEY REFERENCES jobs(id),
    status TEXT NOT NULL CHECK (status IN ('pending', 'sent', 'expired')),
    created_at TEXT NOT NULL,
    next_at TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    message_id TEXT NOT NULL DEFAULT ''
);
CREATE INDEX alert_outbox_by_status ON alert_outbox(status, next_at);
CREATE TABLE monitor_cycles (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    detail TEXT NOT NULL
);
"""
FIT_SCHEMA = """
CREATE TABLE fit_profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    facts TEXT NOT NULL,
    model TEXT NOT NULL
);
CREATE TABLE fit_requests (
    job_id INTEGER PRIMARY KEY REFERENCES jobs(id),
    generation TEXT NOT NULL,
    input_key TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'running', 'complete', 'failed')),
    requested_at TEXT NOT NULL,
    force INTEGER NOT NULL,
    digest TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX fit_requests_by_status ON fit_requests(status, requested_at, job_id);
CREATE TABLE fit_results (
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    input_key TEXT NOT NULL,
    digest TEXT NOT NULL,
    model TEXT NOT NULL,
    report TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (job_id, input_key, digest)
);
CREATE TABLE fit_overrides (
    job_id INTEGER PRIMARY KEY REFERENCES jobs(id),
    label TEXT NOT NULL,
    note TEXT NOT NULL
);
"""
APPLICATION_SCHEMA = """
CREATE TABLE cv_revisions (
    id INTEGER PRIMARY KEY,
    original TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE application_drafts (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    cv_revision INTEGER NOT NULL REFERENCES cv_revisions(id),
    snapshot TEXT NOT NULL,
    created_at TEXT NOT NULL,
    reviewed_at TEXT
);
CREATE INDEX application_drafts_by_job ON application_drafts(job_id, id);
CREATE TABLE application_exports (
    id INTEGER PRIMARY KEY,
    draft_id INTEGER NOT NULL REFERENCES application_drafts(id),
    exported_at TEXT NOT NULL
);
CREATE TABLE application_followups (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    due TEXT NOT NULL,
    note TEXT NOT NULL,
    created_at TEXT NOT NULL,
    completed_at TEXT
);
CREATE INDEX application_followups_by_job ON application_followups(job_id, due, id);
"""
PILOT_SCHEMA = """
CREATE TABLE pilot_window (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL
);
CREATE TABLE pilot_observations (
    job_id INTEGER PRIMARY KEY REFERENCES jobs(id),
    source_id INTEGER NOT NULL REFERENCES sources(id),
    seen_at TEXT NOT NULL,
    relevant INTEGER NOT NULL CHECK (relevant IN (0, 1))
);
CREATE INDEX pilot_observations_by_source ON pilot_observations(source_id, seen_at);
CREATE INDEX source_runs_by_time ON source_runs(checked_at, source_id);
CREATE TABLE pilot_samples (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('manual', 'app', 'coverage', 'duplicate')),
    result TEXT NOT NULL,
    minutes REAL,
    logged_at TEXT NOT NULL
);
"""
SOURCE_EVIDENCE_SCHEMA = """
ALTER TABLE jobs ADD COLUMN location_conflict INTEGER NOT NULL DEFAULT 0;
ALTER TABLE source_jobs ADD COLUMN location TEXT NOT NULL DEFAULT '';
ALTER TABLE source_jobs ADD COLUMN description TEXT NOT NULL DEFAULT '';
ALTER TABLE source_runs ADD COLUMN posting_signature TEXT NOT NULL DEFAULT '';
CREATE TABLE alert_candidates (
    job_id INTEGER PRIMARY KEY REFERENCES jobs(id),
    first_seen TEXT NOT NULL
);
CREATE INDEX alert_candidates_by_age ON alert_candidates(first_seen);
UPDATE source_jobs
SET (location, description) = (SELECT j.location, j.description FROM jobs j WHERE j.id = source_jobs.job_id)
WHERE EXISTS (
    SELECT 1 FROM jobs j JOIN sources s ON s.id = source_jobs.source_id
    WHERE j.id = source_jobs.job_id AND j.source = s.provider || ':' || s.token
      AND j.external_id = source_jobs.external_id
);
"""
JOB_COLUMNS = """jobs.*, CASE (SELECT min(misses) FROM source_jobs WHERE job_id = jobs.id)
    WHEN 0 THEN 'open' WHEN 1 THEN 'possibly_closed' WHEN 2 THEN 'closed' ELSE 'unknown'
    END AS listing_state"""


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path | str):
        self.path = Path(path)

    @contextmanager
    def _connect(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            yield db

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0 and not db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                for statement in SCHEMA.strip().rstrip(";").split(";"):
                    db.execute(statement)
                db.execute("INSERT INTO preferences VALUES (1, ?, ?, 2)", (DEFAULT_ROLES, DEFAULT_LOCATIONS))
                db.execute(f"PRAGMA application_id = {APP_ID}")
                db.execute("PRAGMA user_version = 1")
                version = 1
            else:
                self._check_schema(db)
            if version == 1:
                for statement in DISCOVERY_SCHEMA.strip().rstrip(";").split(";"):
                    db.execute(statement)
                db.executemany("UPDATE jobs SET job_type = ? WHERE id = ?",
                               [(job_kind(row["title"]), row["id"]) for row in db.execute("SELECT id, title FROM jobs")])
                db.execute("PRAGMA user_version = 2")
                version = 2
            if version == 2:
                for statement in MONITOR_SCHEMA.strip().rstrip(";").split(";"):
                    db.execute(statement)
                db.execute("PRAGMA user_version = 3")
                version = 3
            if version == 3:
                for statement in FIT_SCHEMA.strip().rstrip(";").split(";"):
                    db.execute(statement)
                db.execute("INSERT INTO fit_profile VALUES (1, '', ?)", (DEFAULT_MODEL,))
                db.execute("PRAGMA user_version = 4")
                version = 4
            if version == 4:
                for statement in APPLICATION_SCHEMA.strip().rstrip(";").split(";"):
                    db.execute(statement)
                db.execute("PRAGMA user_version = 5")
                version = 5
            if version == 5:
                for statement in PILOT_SCHEMA.strip().rstrip(";").split(";"):
                    db.execute(statement)
                db.execute("PRAGMA user_version = 6")
                version = 6
            if version == 6:
                for statement in SOURCE_EVIDENCE_SCHEMA.strip().rstrip(";").split(";"):
                    db.execute(statement)
                db.execute("PRAGMA user_version = 7")
                version = 7
            if version == 7:
                for statement in IDENTITY_SCHEMA.strip().rstrip(";").split(";"):
                    db.execute(statement)
                for job_id in migrate_official_identities(db, URL_ALIAS):
                    self._resolve_source_evidence(db, job_id)
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            db.executemany("INSERT OR IGNORE INTO sources(provider, token, company) VALUES (?, ?, ?)", STARTER_SOURCES)

    @staticmethod
    def _check_schema(db) -> None:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if db.execute("PRAGMA application_id").fetchone()[0] != APP_ID or not 1 <= version <= SCHEMA_VERSION:
            raise ValueError("This database does not match the Job Search schema.")
        for table, fields in (
            ("jobs", "id, identity, title, company, url, location, description, source, external_id, "
                     "posted_at, deadline, first_seen, last_seen, stage, archived"),
            ("stage_events", "id, job_id, stage, note, created_at"),
            ("posting_aliases", "source, external_id, job_id"),
            ("preferences", "id, roles, locations, max_years"),
        ):
            db.execute(f"SELECT {fields} FROM {table} LIMIT 0")
        if not db.execute("SELECT 1 FROM preferences WHERE id = 1").fetchone():
            raise ValueError("This database is missing its search preferences record.")
        if version >= 2:
            db.execute("SELECT job_type FROM jobs LIMIT 0")
            for table in ("sources", "source_runs", "source_jobs", "saved_searches"):
                db.execute(f"SELECT id FROM {table} LIMIT 0" if table != "source_jobs"
                           else "SELECT source_id, job_id, external_id, url, last_seen, misses FROM source_jobs LIMIT 0")
        if version >= 3:
            if not db.execute("SELECT topic, enabled, interval_minutes FROM monitor_settings WHERE id = 1").fetchone():
                raise ValueError("This database is missing its monitoring settings.")
            for table in ("alert_baselines", "alert_outbox", "monitor_cycles"):
                db.execute(f"SELECT * FROM {table} LIMIT 0")
        if version >= 4:
            if not db.execute("SELECT facts, model FROM fit_profile WHERE id = 1").fetchone():
                raise ValueError("This database is missing its local fit profile.")
            for table in ("fit_requests", "fit_results", "fit_overrides"):
                db.execute(f"SELECT * FROM {table} LIMIT 0")
        if version >= 5:
            for table in ("cv_revisions", "application_drafts", "application_exports", "application_followups"):
                db.execute(f"SELECT * FROM {table} LIMIT 0")
        if version >= 6:
            for table in ("pilot_window", "pilot_observations", "pilot_samples"):
                db.execute(f"SELECT * FROM {table} LIMIT 0")
        if version >= 7:
            db.execute("SELECT location_conflict FROM jobs LIMIT 0")
            db.execute("SELECT location, description FROM source_jobs LIMIT 0")
            db.execute("SELECT posting_signature FROM source_runs LIMIT 0")
            db.execute("SELECT job_id, first_seen FROM alert_candidates LIMIT 0")
        if version >= 8:
            db.execute("SELECT old_id, job_id FROM job_redirects LIMIT 0")
            db.execute("SELECT job_id, original_job_id, snapshot FROM merged_alerts LIMIT 0")

    def save_posting(self, posting: Posting) -> int:
        return self.save_postings([posting])[0]

    def save_postings(self, postings: list[Posting]) -> list[int]:
        """Validate a complete batch before writing so a failed import can be retried."""
        batch = [posting.validated() for posting in postings]
        now = timestamp()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            job_ids = [self._save(db, posting, now) for posting in batch]
            for job_id in set(job_ids):
                self._resolve_source_evidence(db, job_id)
            return job_ids

    @staticmethod
    def _save(db, posting: Posting, now: str) -> int:
        url_identity = posting.identity
        known = db.execute(
            """SELECT jobs.identity FROM posting_aliases alias JOIN jobs ON jobs.id = alias.job_id
               WHERE (alias.source = ? AND alias.external_id = ?)
                  OR (alias.source = ? AND alias.external_id = ?)
               ORDER BY alias.source = ? LIMIT 1""",
            (posting.source, posting.external_id, URL_ALIAS, url_identity, URL_ALIAS),
        ).fetchone()
        identity = known["identity"] if known else url_identity
        job_id = db.execute(
            """INSERT INTO jobs(id, identity, title, company, url, location, description, source,
                                        external_id, posted_at, deadline, first_seen, last_seen, job_type)
                       VALUES ((SELECT max(coalesce((SELECT max(id) FROM jobs), 0),
                                           coalesce((SELECT max(old_id) FROM job_redirects), 0)) + 1),
                               ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(identity) DO UPDATE SET
                           title = excluded.title, company = excluded.company,
                           url = CASE WHEN excluded.source = 'manual' AND jobs.source <> 'manual'
                                      THEN jobs.url ELSE excluded.url END,
                           location = coalesce(nullif(excluded.location, ''), jobs.location),
                           description = coalesce(nullif(excluded.description, ''), jobs.description),
                           source = CASE WHEN excluded.source = 'manual' THEN jobs.source ELSE excluded.source END,
                           external_id = coalesce(nullif(excluded.external_id, ''), jobs.external_id),
                           posted_at = coalesce(nullif(excluded.posted_at, ''), jobs.posted_at),
                           deadline = coalesce(nullif(excluded.deadline, ''), jobs.deadline),
                           job_type = coalesce(nullif(excluded.job_type, 'unknown'), jobs.job_type),
                           last_seen = excluded.last_seen
                       RETURNING id""",
            (identity, posting.title, posting.company, posting.url, posting.location, posting.description,
             posting.source, posting.external_id, posting.posted_at, posting.deadline, now, now, posting.job_type),
        ).fetchone()[0]
        if posting.external_id:
            db.execute("INSERT OR IGNORE INTO posting_aliases VALUES (?, ?, ?)",
                       (posting.source, posting.external_id, job_id))
        db.execute("INSERT OR IGNORE INTO posting_aliases VALUES (?, ?, ?)", (URL_ALIAS, url_identity, job_id))
        return job_id

    def get_job(self, job_id: int) -> dict | None:
        with self._connect() as db:
            row = db.execute(f"SELECT {JOB_COLUMNS} FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return dict(row) if row else None

    def redirected_job_id(self, old_id: int) -> int | None:
        with self._connect() as db:
            row = db.execute("SELECT job_id FROM job_redirects WHERE old_id = ?", (old_id,)).fetchone()
            return row["job_id"] if row else None

    def list_jobs(self, include_archived: bool = False) -> list[dict]:
        with self._connect() as db:
            return [dict(row) for row in db.execute(
                f"SELECT {JOB_COLUMNS} FROM jobs WHERE archived = 0 OR ? ORDER BY last_seen DESC, id DESC",
                (int(include_archived),),
            )]

    def save_source(self, source: Source) -> int:
        source = source.validated()
        with self._connect() as db:
            return db.execute(
                """INSERT INTO sources(provider, token, company) VALUES (?, ?, ?)
                   ON CONFLICT(provider, token) DO UPDATE SET company = excluded.company RETURNING id""",
                (source.provider, source.token, source.company),
            ).fetchone()[0]

    def get_source(self, source_id: int) -> Source:
        with self._connect() as db:
            row = db.execute("SELECT provider, token, company FROM sources WHERE id = ?", (source_id,)).fetchone()
            if row is None:
                raise LookupError("Source not found.")
            return Source(*row)

    def list_sources(self) -> list[dict]:
        with self._connect() as db:
            return [dict(row) for row in db.execute("""
                SELECT s.*, r.status, r.count, r.message, r.checked_at,
                       (SELECT max(checked_at) FROM source_runs WHERE source_id = s.id
                        AND status = 'complete') AS last_complete
                FROM sources s LEFT JOIN source_runs r ON r.id = (
                    SELECT max(id) FROM source_runs WHERE source_id = s.id
                ) ORDER BY s.company COLLATE NOCASE, s.provider
            """)]

    def source_runs(self, source_id: int) -> list[dict]:
        with self._connect() as db:
            return [dict(row) for row in db.execute(
                """SELECT status, count, message, checked_at FROM source_runs
                   WHERE source_id = ? ORDER BY id DESC""", (source_id,))]

    def job_sources(self, job_id: int) -> list[dict]:
        with self._connect() as db:
            return [dict(row) for row in db.execute(
                """SELECT sources.company, sources.provider, source_jobs.url, source_jobs.last_seen,
                          source_jobs.misses, source_jobs.location
                   FROM source_jobs JOIN sources ON sources.id = source_jobs.source_id
                   WHERE source_jobs.job_id = ? ORDER BY sources.provider""", (job_id,))]

    def employer_jobs(self, job: dict) -> list[dict]:
        with self._connect() as db:
            return [dict(row) for row in db.execute(
                """SELECT id, title, company, location FROM jobs
                   WHERE company = ? COLLATE NOCASE AND id <> ? ORDER BY last_seen DESC, id DESC LIMIT 40""",
                (job["company"], job["id"]))]

    @staticmethod
    def _resolve_source_evidence(db, job_id):
        observations = db.execute(
            """SELECT sj.location, sj.description FROM source_jobs sj JOIN sources s ON sj.source_id = s.id
               WHERE sj.job_id = ? AND sj.misses < 2 ORDER BY sj.misses, s.provider, s.token""",
            (job_id,),
        ).fetchall()
        specific, generic = [], []
        scopes = set()
        descriptions = []
        for item in observations:
            location = item["location"]
            normalized = " ".join(re.findall(r"\w+", location.casefold()))
            if location:
                if normalized in {"remote", "hybrid", "onsite", "on site", "multiple locations", "unspecified", "unknown"}:
                    generic.append(location)
                else:
                    specific.append(location)
            scopes.update(remote_source_scope(location, item["description"], DEFAULT_LOCATIONS))
            if item["description"]:
                descriptions.append(item["description"])
        location = " / ".join(dict.fromkeys(specific)) if specific else next(iter(generic), "")
        description = max(descriptions, key=description_priority, default="")
        db.execute("""UPDATE jobs SET location = coalesce(nullif(?, ''), location),
                      description = coalesce(nullif(?, ''), description), location_conflict = ? WHERE id = ?""",
                   (location, description, int(len(scopes) > 1), job_id))

    def record_scan(self, source_id: int, scan: Scan) -> int:
        source = self.get_source(source_id)
        batch = [replace(posting, source=source.key, company=source.company).validated() for posting in scan.postings]
        if source.provider == "careerpage":
            complete = False  # Heuristic observations can never establish a closure.
        elif batch:
            complete = (scan.complete and all(posting.external_id.strip() for posting in batch)
                        and len({posting.external_id for posting in batch}) == len(batch))
        else:
            complete = scan.complete and scan.confirmed_empty and not scan.unlisted_ids
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            now = timestamp()
            instant = datetime.fromisoformat(now)
            oldest_candidate = (instant - timedelta(hours=48)).isoformat(timespec="seconds")
            message = scan.message
            signature = ""
            if complete and batch:
                signature = sha256("\0".join(sorted(posting.external_id for posting in batch)).encode()).hexdigest()
                recent = db.execute(
                    """SELECT status, message, posting_signature FROM source_runs
                       WHERE source_id = ? ORDER BY id DESC LIMIT 1""",
                    (source_id,),
                ).fetchone()
                previous = db.execute(
                    "SELECT count FROM source_runs WHERE source_id = ? AND status = 'complete' ORDER BY id DESC LIMIT 1",
                    (source_id,),
                ).fetchone()
                if previous and previous["count"] >= 10 and len(batch) * 3 < previous["count"] and not (
                    recent["status"] == "partial" and recent["message"] == VERIFYING_SOURCE_DROP
                    and recent["posting_signature"] == signature
                ):
                    complete = False
                    message = VERIFYING_SOURCE_DROP
            watching = db.execute("SELECT 1 FROM monitor_settings WHERE id = 1 AND enabled = 1 AND topic != ''").fetchone()
            baselined = watching and db.execute("SELECT 1 FROM alert_baselines WHERE source_id = ?", (source_id,)).fetchone()
            pilot = db.execute("SELECT 1 FROM pilot_window WHERE start_at <= ? AND ? < end_at", (now, now)).fetchone()
            previous_max = db.execute("SELECT coalesce(max(id), 0) FROM jobs").fetchone()[0]
            preferences = db.execute("SELECT * FROM preferences WHERE id = 1").fetchone() if baselined or pilot else None
            if baselined:
                db.execute("DELETE FROM alert_candidates WHERE first_seen < ?", (oldest_candidate,))
            run_id = db.execute(
                """INSERT INTO source_runs(source_id, status, count, message, checked_at, posting_signature)
                   VALUES (?, ?, ?, ?, ?, ?) RETURNING id""",
                (source_id, "complete" if complete else "partial", len(batch),
                 message or ("" if complete else "Unable to verify a complete board."), now, signature),
            ).fetchone()[0]
            db.execute("CREATE TEMP TABLE seen (job_id INTEGER PRIMARY KEY)")
            for posting in batch:
                job_id = self._save(db, posting, now)
                db.execute(
                    """INSERT INTO source_jobs(source_id, job_id, external_id, url, last_seen, location, description)
                       VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(source_id, job_id) DO UPDATE SET
                       external_id = excluded.external_id, url = excluded.url,
                       last_seen = excluded.last_seen, misses = 0, location = excluded.location,
                       description = excluded.description""",
                    (source_id, job_id, posting.external_id, posting.url, now, posting.location, posting.description),
                )
                db.execute("INSERT OR IGNORE INTO seen VALUES (?)", (job_id,))
            refreshed = {row[0] for row in db.execute("SELECT job_id FROM seen")}
            for external_id in scan.unlisted_ids:
                db.execute("""INSERT OR IGNORE INTO seen SELECT job_id FROM source_jobs
                              WHERE source_id = ? AND external_id = ?""", (source_id, external_id))
                db.execute("""UPDATE source_jobs SET misses = 0, last_seen = ?
                              WHERE source_id = ? AND external_id = ?""", (now, source_id, external_id))
            if complete:
                removed = db.execute(
                    """UPDATE source_jobs SET misses = min(2, misses + 1)
                       WHERE source_id = ? AND misses < 2 AND job_id NOT IN (SELECT job_id FROM seen)
                       RETURNING job_id""", (source_id,))
                refresh_evidence = refreshed | {row[0] for row in removed}
            else:
                refresh_evidence = refreshed
            for job_id in refresh_evidence:
                self._resolve_source_evidence(db, job_id)
            if preferences is not None:
                for job_id in sorted(refreshed):
                    is_new = job_id > previous_max
                    if baselined and is_new:
                        db.execute("INSERT OR IGNORE INTO alert_candidates VALUES (?, ?)", (job_id, now))
                    can_alert = baselined and db.execute(
                        "SELECT 1 FROM alert_candidates WHERE job_id = ?", (job_id,)
                    ).fetchone()
                    if not can_alert and not (pilot and is_new):
                        continue
                    job = dict(db.execute(f"SELECT {JOB_COLUMNS} FROM jobs WHERE id = ?", (job_id,)).fetchone())
                    relevant = bool(job["url"]) and assess(job, preferences, now=instant).status == "match"
                    if pilot and is_new:
                        db.execute("INSERT OR IGNORE INTO pilot_observations VALUES (?, ?, ?, ?)",
                                   (job_id, source_id, now, int(relevant)))
                    if can_alert and relevant and not job["archived"]:
                        db.execute("""INSERT OR IGNORE INTO alert_outbox(job_id, status, created_at, next_at)
                                      VALUES (?, 'pending', ?, ?)""", (job_id, now, now))
                        db.execute("DELETE FROM alert_candidates WHERE job_id = ?", (job_id,))
            initial_sightings = (
                scan.baseline_ready or
                source.provider == "careerpage" and scan.message.startswith("Career page found ")
                or source.provider == "workable" and scan.message.startswith("Workable's public listing")
            )
            if watching and (complete or (batch and initial_sightings)):
                db.execute("INSERT OR IGNORE INTO alert_baselines VALUES (?)", (source_id,))
        return run_id

    def record_failure(self, source_id: int, message: str) -> None:
        with self._connect() as db:
            db.execute("""INSERT INTO source_runs(source_id, status, count, message, checked_at)
                          VALUES (?, 'failed', 0, ?, ?)""", (source_id, message[:400], timestamp()))

    def configure_monitor(self, topic: str, enabled: bool, interval_minutes: int = 5) -> None:
        topic = topic.strip().removeprefix("https://ntfy.sh/").rstrip("/")
        if topic and not re.fullmatch(r"[a-zA-Z0-9_-]{20,64}", topic):
            raise ValueError("Use a private-looking ntfy.sh topic with 20–64 letters, digits, underscores or hyphens.")
        if enabled and not topic:
            raise ValueError("Set your ntfy topic before enabling monitoring.")
        if not isinstance(interval_minutes, int) or not 5 <= interval_minutes <= 240:
            raise ValueError("Choose a scan interval from 5 to 240 minutes.")
        with self._connect() as db:
            db.execute("UPDATE monitor_settings SET topic = ?, enabled = ?, interval_minutes = ? WHERE id = 1",
                       (topic, int(enabled), interval_minutes))

    def monitor_settings(self) -> dict:
        with self._connect() as db:
            return dict(db.execute("SELECT topic, enabled, interval_minutes FROM monitor_settings WHERE id = 1").fetchone())

    def alert_baselines(self) -> set[int]:
        with self._connect() as db:
            return {row[0] for row in db.execute("SELECT source_id FROM alert_baselines")}

    def outbox(self) -> list[dict]:
        with self._connect() as db:
            return [dict(item) for item in db.execute("""
                SELECT a.*, jobs.title, jobs.company FROM alert_outbox a JOIN jobs ON jobs.id = a.job_id
                ORDER BY a.created_at DESC, a.job_id DESC LIMIT 100
            """)]

    def due_alerts(self, now: str, cutoff: str) -> list[dict]:
        with self._connect() as db:
            db.execute("""UPDATE alert_outbox SET status = 'expired', last_error = 'Delivery window expired.'
                          WHERE status = 'pending' AND created_at < ?""", (cutoff,))
            return [dict(row) for row in db.execute(
                """SELECT job_id, attempts FROM alert_outbox WHERE status = 'pending' AND next_at <= ?
                   ORDER BY next_at, job_id LIMIT 10""", (now,))]

    def update_alert(self, job_id: int, status: str, next_at: str, error: str = "", message_id: str = "",
                     *, attempted: bool = True) -> None:
        with self._connect() as db:
            db.execute("""UPDATE alert_outbox SET status = ?, next_at = ?, attempts = attempts + ?,
                          last_error = ?, message_id = ? WHERE job_id = ? AND status = 'pending'""",
                       (status, next_at, int(attempted), error[:400], message_id[:100], job_id))

    def save_cycle(self, started_at: str, detail: str) -> None:
        with self._connect() as db:
            db.execute("INSERT INTO monitor_cycles(started_at, finished_at, detail) VALUES (?, ?, ?)",
                       (started_at, timestamp(), detail))
            db.execute("DELETE FROM monitor_cycles WHERE id <= (SELECT max(id) - 80 FROM monitor_cycles)")

    def recent_cycles(self) -> list[dict]:
        with self._connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT started_at, finished_at, detail FROM monitor_cycles ORDER BY id DESC LIMIT 12")]

    def save_search(self, name, keywords="", job_type="all", fit="all") -> int:
        name, keywords = name.strip(), keywords.strip()
        if not name or len(name) > 80 or len(keywords) > 200:
            raise ValueError("Enter a search name up to 80 characters and keywords up to 200.")
        if job_type not in {"all", *JOB_TYPES} or fit not in {"all", *FIT_LABELS}:
            raise ValueError("Choose a supported job type and match filter.")
        with self._connect() as db:
            return db.execute("""INSERT INTO saved_searches(name, keywords, job_type, fit)
                                 VALUES (?, ?, ?, ?) RETURNING id""", (name, keywords, job_type, fit)).fetchone()[0]

    def list_searches(self) -> list[dict]:
        with self._connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM saved_searches ORDER BY name COLLATE NOCASE, id")]

    def delete_search(self, search_id: int) -> None:
        with self._connect() as db:
            if not db.execute("DELETE FROM saved_searches WHERE id = ?", (search_id,)).rowcount:
                raise LookupError("Saved search not found.")

    def set_stage(self, job_id: int, stage: str, note: str = "") -> None:
        if stage not in STAGES:
            raise ValueError("Choose an application stage.")
        note = note.strip()
        if len(note) > 4000:
            raise ValueError("Keep the note under 4,000 characters.")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            job = db.execute("SELECT stage FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if job is None:
                raise LookupError("Job not found.")
            if job["stage"] == stage:
                last = db.execute("SELECT note FROM stage_events WHERE job_id = ? ORDER BY id DESC LIMIT 1",
                                  (job_id,)).fetchone()
                if not note or (last and last["note"] == note):
                    return
            db.execute("UPDATE jobs SET stage = ? WHERE id = ?", (stage, job_id))
            db.execute("INSERT INTO stage_events(job_id, stage, note, created_at) VALUES (?, ?, ?, ?)",
                       (job_id, stage, note, timestamp()))

    def stage_history(self, job_id: int) -> list[dict]:
        with self._connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT stage, note, created_at FROM stage_events WHERE job_id = ? ORDER BY id", (job_id,))]

    def set_archived(self, job_id: int, archived: bool) -> None:
        with self._connect() as db:
            if not db.execute("UPDATE jobs SET archived = ? WHERE id = ?", (int(archived), job_id)).rowcount:
                raise LookupError("Job not found.")

    def get_preferences(self) -> dict:
        with self._connect() as db:
            return dict(db.execute("SELECT roles, locations, max_years FROM preferences WHERE id = 1").fetchone())

    def save_preferences(self, roles: str, locations: str, max_years: int) -> None:
        roles, locations = roles.strip(), locations.strip()
        if not roles or not locations or len(roles) > 500 or len(locations) > 500:
            raise ValueError("Enter target roles and locations, up to 500 characters each.")
        if not isinstance(max_years, int) or not 0 <= max_years <= 30:
            raise ValueError("Enter an experience target from 0 to 30 years.")
        with self._connect() as db:
            db.execute("UPDATE preferences SET roles = ?, locations = ?, max_years = ? WHERE id = 1",
                       (roles, locations, max_years))

    @staticmethod
    def _copy_database(source: Path, destination: Path) -> None:
        if not source.is_file():
            raise FileNotFoundError(source)
        if source.resolve() == destination.resolve():
            raise ValueError("Choose a different destination file.")
        with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            Store._check_schema(db)
            if (db.execute("PRAGMA quick_check").fetchall() != [("ok",)]
                    or db.execute("PRAGMA foreign_key_check").fetchone()):
                raise ValueError("The source database did not pass its integrity check.")
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open("xb"):
                pass
            try:
                with closing(sqlite3.connect(destination)) as snapshot:
                    db.backup(snapshot)
            except BaseException:
                destination.unlink(missing_ok=True)
                raise

    def backup(self, path: Path | str) -> None:
        self._copy_database(self.path, Path(path))

    @staticmethod
    def restore_to(source: Path | str, destination: Path | str) -> None:
        Store._copy_database(Path(source), Path(destination))
