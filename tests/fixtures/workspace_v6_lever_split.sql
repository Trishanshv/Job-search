-- Synthetic database from schema v6, before provider URL variants were merged.
PRAGMA application_id = 1246971201;
PRAGMA user_version = 6;
BEGIN TRANSACTION;
CREATE TABLE alert_baselines (
    source_id INTEGER PRIMARY KEY REFERENCES sources(id)
);
INSERT INTO "alert_baselines" VALUES(14);
CREATE TABLE alert_outbox (
    job_id INTEGER PRIMARY KEY REFERENCES jobs(id),
    status TEXT NOT NULL CHECK (status IN ('pending', 'sent', 'expired')),
    created_at TEXT NOT NULL,
    next_at TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    message_id TEXT NOT NULL DEFAULT ''
);
INSERT INTO "alert_outbox" VALUES(3,'sent','2026-12-11T08:01:00+00:00','2026-12-11T08:02:00+00:00',1,'','synthetic-v6-accepted');
CREATE TABLE application_drafts (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    cv_revision INTEGER NOT NULL REFERENCES cv_revisions(id),
    snapshot TEXT NOT NULL,
    created_at TEXT NOT NULL,
    reviewed_at TEXT
);
INSERT INTO "application_drafts" VALUES(1,1,1,'{"title": "Backend Software Intern", "company": "Example Labs", "url": "https://jobs.lever.co/example-split/decece5a-e474-46a8-a2f7-d886458b9c3e/apply", "selected": ["Example Applicant", "Projects:", "Built Python APIs for a classroom project."], "fit": ["The role, location and early-career signals match your preferences."], "answers": ["Why this role? I’m interested in the Backend Software Intern opening at Example Labs and would like to discuss how the experience in my CV relates to the work.", "What relevant experience would you bring? Choose a fact from the tailored CV and describe your own contribution and the outcome.", "What is your availability and eligibility? Add your actual dates and confirm the employer’s requirements."], "recruiter": "Hello Example Labs recruiting team,\n\nI’m interested in the Backend Software Intern opening. I’d welcome the chance to discuss my background and what success looks like in this role.\n\nThank you.", "interview": ["What would you prioritize in your first weeks as a Backend Software Intern?", "Which project best demonstrates your contribution? Explain your decisions and the outcome.", "What would you ask the Example Labs team to clarify about this posting?"]}','2026-12-11T11:09:04+00:00','2026-12-11T11:09:04+00:00');
CREATE TABLE application_exports (
    id INTEGER PRIMARY KEY,
    draft_id INTEGER NOT NULL REFERENCES application_drafts(id),
    exported_at TEXT NOT NULL
);
INSERT INTO "application_exports" VALUES(1,1,'2026-12-11T11:09:04+00:00');
CREATE TABLE application_followups (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    due TEXT NOT NULL,
    note TEXT NOT NULL,
    created_at TEXT NOT NULL,
    completed_at TEXT
);
INSERT INTO "application_followups" VALUES(1,1,'2026-12-15','Follow-up from the manual record','2026-12-11T11:09:04+00:00',NULL);
INSERT INTO "application_followups" VALUES(2,3,'2026-12-16','Follow-up from the provider record','2026-12-11T11:09:04+00:00',NULL);
CREATE TABLE cv_revisions (
    id INTEGER PRIMARY KEY,
    original TEXT NOT NULL,
    created_at TEXT NOT NULL
);
INSERT INTO "cv_revisions" VALUES(1,'Example Applicant
Projects:
Built Python APIs for a classroom project.','2026-12-11T11:09:04+00:00');
CREATE TABLE fit_overrides (
    job_id INTEGER PRIMARY KEY REFERENCES jobs(id),
    label TEXT NOT NULL,
    note TEXT NOT NULL
);
CREATE TABLE fit_profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    facts TEXT NOT NULL,
    model TEXT NOT NULL
);
INSERT INTO "fit_profile" VALUES(1,'','qwen3:4b');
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
CREATE TABLE fit_results (
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    input_key TEXT NOT NULL,
    digest TEXT NOT NULL,
    model TEXT NOT NULL,
    report TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (job_id, input_key, digest)
);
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
, job_type TEXT NOT NULL DEFAULT 'unknown');
INSERT INTO "jobs" VALUES(1,'https://jobs.lever.co/example-split/decece5a-e474-46a8-a2f7-d886458b9c3e/apply','Backend Software Intern','Example Labs','https://jobs.lever.co/example-split/decece5a-e474-46a8-a2f7-d886458b9c3e/apply','Pune, India','Build Python APIs.','manual','','','','2026-12-11T08:00:00+00:00','2026-12-11T08:00:00+00:00','applied',0,'internship');
INSERT INTO "jobs" VALUES(2,'https://jobs.lever.co/example-split/f282681a-dff4-45e1-bb5f-d85258137ebc','Backend Software Intern','Example Labs','https://jobs.lever.co/example-split/f282681a-dff4-45e1-bb5f-d85258137ebc','Pune, India','','lever:example-split','f282681a-dff4-45e1-bb5f-d85258137ebc','','','2026-12-11T08:01:00+00:00','2026-12-11T08:01:00+00:00','new',0,'internship');
INSERT INTO "jobs" VALUES(3,'https://jobs.lever.co/example-split/decece5a-e474-46a8-a2f7-d886458b9c3e','Backend Software Intern','Example Labs','https://jobs.lever.co/example-split/decece5a-e474-46a8-a2f7-d886458b9c3e','Pune, India','Build Python APIs.','lever:example-split','decece5a-e474-46a8-a2f7-d886458b9c3e','','','2026-12-11T08:01:00+00:00','2026-12-11T08:01:00+00:00','interview',0,'internship');
CREATE TABLE monitor_cycles (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE TABLE monitor_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    topic TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
    interval_minutes INTEGER NOT NULL DEFAULT 5 CHECK (interval_minutes BETWEEN 5 AND 240)
);
INSERT INTO "monitor_settings" VALUES(1,'synthetic-fixture-topic',1,5);
CREATE TABLE pilot_observations (
    job_id INTEGER PRIMARY KEY REFERENCES jobs(id),
    source_id INTEGER NOT NULL REFERENCES sources(id),
    seen_at TEXT NOT NULL,
    relevant INTEGER NOT NULL CHECK (relevant IN (0, 1))
);
CREATE TABLE pilot_samples (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('manual', 'app', 'coverage', 'duplicate')),
    result TEXT NOT NULL,
    minutes REAL,
    logged_at TEXT NOT NULL
);
CREATE TABLE pilot_window (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL
);
CREATE TABLE posting_aliases (
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    PRIMARY KEY (source, external_id)
);
INSERT INTO "posting_aliases" VALUES('@url','https://jobs.lever.co/example-split/decece5a-e474-46a8-a2f7-d886458b9c3e/apply',1);
INSERT INTO "posting_aliases" VALUES('lever:example-split','f282681a-dff4-45e1-bb5f-d85258137ebc',2);
INSERT INTO "posting_aliases" VALUES('@url','https://jobs.lever.co/example-split/f282681a-dff4-45e1-bb5f-d85258137ebc',2);
INSERT INTO "posting_aliases" VALUES('lever:example-split','decece5a-e474-46a8-a2f7-d886458b9c3e',3);
INSERT INTO "posting_aliases" VALUES('@url','https://jobs.lever.co/example-split/decece5a-e474-46a8-a2f7-d886458b9c3e',3);
CREATE TABLE preferences (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    roles TEXT NOT NULL,
    locations TEXT NOT NULL,
    max_years INTEGER NOT NULL CHECK (max_years BETWEEN 0 AND 30)
);
INSERT INTO "preferences" VALUES(1,'Software engineering, AI/ML, Data','India, Remote open to India',2);
CREATE TABLE saved_searches (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    keywords TEXT NOT NULL,
    job_type TEXT NOT NULL,
    fit TEXT NOT NULL
);
CREATE TABLE source_jobs (
    source_id INTEGER NOT NULL REFERENCES sources(id),
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    external_id TEXT NOT NULL,
    url TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    misses INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (source_id, job_id)
);
INSERT INTO "source_jobs" VALUES(14,2,'f282681a-dff4-45e1-bb5f-d85258137ebc','https://jobs.lever.co/example-split/f282681a-dff4-45e1-bb5f-d85258137ebc','2026-12-11T08:01:00+00:00',0);
INSERT INTO "source_jobs" VALUES(14,3,'decece5a-e474-46a8-a2f7-d886458b9c3e','https://jobs.lever.co/example-split/decece5a-e474-46a8-a2f7-d886458b9c3e','2026-12-11T08:01:00+00:00',0);
CREATE TABLE source_runs (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    status TEXT NOT NULL CHECK (status IN ('complete', 'partial', 'failed')),
    count INTEGER NOT NULL,
    message TEXT NOT NULL,
    checked_at TEXT NOT NULL
);
INSERT INTO "source_runs" VALUES(1,14,'complete',1,'','2026-12-11T08:01:00+00:00');
INSERT INTO "source_runs" VALUES(2,14,'complete',2,'','2026-12-11T08:01:00+00:00');
CREATE TABLE sources (
    id INTEGER PRIMARY KEY,
    provider TEXT NOT NULL,
    token TEXT NOT NULL,
    company TEXT NOT NULL,
    UNIQUE(provider, token)
);
INSERT INTO "sources" VALUES(1,'greenhouse','sigmoid','Sigmoid');
INSERT INTO "sources" VALUES(2,'greenhouse','groww','Groww');
INSERT INTO "sources" VALUES(3,'greenhouse','razorpaysoftwareprivatelimited','Razorpay');
INSERT INTO "sources" VALUES(4,'greenhouse','gravitonresearchcapital','Graviton Research Capital');
INSERT INTO "sources" VALUES(5,'lever','hevodata','Hevo Data');
INSERT INTO "sources" VALUES(6,'lever','cred','CRED');
INSERT INTO "sources" VALUES(7,'lever','zeta','Zeta');
INSERT INTO "sources" VALUES(8,'ashby','bolna','Bolna');
INSERT INTO "sources" VALUES(9,'ashby','perplexity','Perplexity');
INSERT INTO "sources" VALUES(10,'smartrecruiters','Freshworks','Freshworks');
INSERT INTO "sources" VALUES(11,'personio','cuculus-gmbh','Cuculus');
INSERT INTO "sources" VALUES(12,'workable','richpanel-1','Richpanel');
INSERT INTO "sources" VALUES(13,'workable','bestex-research','BestEx Research');
INSERT INTO "sources" VALUES(14,'lever','example-split','Example Labs');
CREATE TABLE stage_events (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    stage TEXT NOT NULL,
    note TEXT NOT NULL,
    created_at TEXT NOT NULL
);
INSERT INTO "stage_events" VALUES(1,1,'applied','Application submitted on the original manual record','2026-12-11T08:00:00+00:00');
INSERT INTO "stage_events" VALUES(2,3,'interview','Interview booked on the provider record','2026-12-11T08:01:00+00:00');
CREATE INDEX stage_events_by_job ON stage_events(job_id, id);
CREATE INDEX source_runs_by_source ON source_runs(source_id, id);
CREATE INDEX observations_by_job ON source_jobs(job_id, misses);
CREATE INDEX alert_outbox_by_status ON alert_outbox(status, next_at);
CREATE INDEX fit_requests_by_status ON fit_requests(status, requested_at, job_id);
CREATE INDEX application_drafts_by_job ON application_drafts(job_id, id);
CREATE INDEX application_followups_by_job ON application_followups(job_id, due, id);
CREATE INDEX pilot_observations_by_source ON pilot_observations(source_id, seen_at);
CREATE INDEX source_runs_by_time ON source_runs(checked_at, source_id);
COMMIT;
