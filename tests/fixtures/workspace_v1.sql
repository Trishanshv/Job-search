PRAGMA application_id = 0x4A534541;
PRAGMA user_version = 1;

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

INSERT INTO jobs VALUES (
    27, 'greenhouse:27', 'Software Engineer Intern', 'Example Labs',
    'https://job-boards.greenhouse.io/example/jobs/27', 'Pune, India',
    'Support Python applications', 'greenhouse:example', '27',
    '2026-12-01', '2026-12-14', '2026-12-02T00:00:00+00:00',
    '2026-12-03T00:00:00+00:00', 'applied', 0
);
INSERT INTO stage_events VALUES (
    1, 27, 'applied', 'Submitted before migration', '2026-12-03T00:00:00+00:00'
);
INSERT INTO posting_aliases VALUES ('@url', 'greenhouse:27', 27);
INSERT INTO posting_aliases VALUES ('greenhouse:example', '27', 27);
INSERT INTO preferences VALUES (1, 'Backend, Data', 'Pune, Remote India', 2);
