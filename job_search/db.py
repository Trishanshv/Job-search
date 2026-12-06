from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

from .models import Posting, STAGES


APP_ID = 0x4A534541
SCHEMA_VERSION = 1
URL_ALIAS = "@url"
DEFAULT_ROLES = "Software engineering, AI/ML, Data"
DEFAULT_LOCATIONS = "India, Remote open to India"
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
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            else:
                self._check_schema(db)

    @staticmethod
    def _check_schema(db) -> None:
        if (db.execute("PRAGMA application_id").fetchone()[0] != APP_ID
                or db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION):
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

    def save_posting(self, posting: Posting) -> int:
        return self.save_postings([posting])[0]

    def save_postings(self, postings: list[Posting]) -> list[int]:
        """Validate a complete batch before writing so a failed import can be retried."""
        batch = [posting.validated() for posting in postings]
        now = timestamp()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            return [self._save(db, posting, now) for posting in batch]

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
            """INSERT INTO jobs(identity, title, company, url, location, description, source,
                                        external_id, posted_at, deadline, first_seen, last_seen)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                           last_seen = excluded.last_seen
                       RETURNING id""",
            (identity, posting.title, posting.company, posting.url, posting.location, posting.description,
             posting.source, posting.external_id, posting.posted_at, posting.deadline, now, now),
        ).fetchone()[0]
        if posting.external_id:
            db.execute("INSERT OR IGNORE INTO posting_aliases VALUES (?, ?, ?)",
                       (posting.source, posting.external_id, job_id))
        db.execute("INSERT OR IGNORE INTO posting_aliases VALUES (?, ?, ?)", (URL_ALIAS, url_identity, job_id))
        return job_id

    def get_job(self, job_id: int) -> dict | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return dict(row) if row else None

    def list_jobs(self, include_archived: bool = False) -> list[dict]:
        with self._connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM jobs WHERE archived = 0 OR ? ORDER BY last_seen DESC, id DESC",
                (int(include_archived),),
            )]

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
