from collections import defaultdict
import json
from urllib.parse import urlsplit

from .models import official_application_key


IDENTITY_SCHEMA = """
CREATE TABLE job_redirects (
    old_id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id)
);
CREATE TABLE merged_alerts (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    original_job_id INTEGER NOT NULL,
    snapshot TEXT NOT NULL
);
"""


def _keep_one(db, table, order, target, duplicate):
    winner = db.execute(
        f"SELECT job_id FROM {table} WHERE job_id IN (?, ?) ORDER BY {order}, job_id LIMIT 1",
        (target, duplicate),
    ).fetchone()
    if winner and winner[0] == duplicate:
        db.execute(f"DELETE FROM {table} WHERE job_id = ?", (target,))
        db.execute(f"UPDATE {table} SET job_id = ? WHERE job_id = ?", (target, duplicate))
    else:
        db.execute(f"DELETE FROM {table} WHERE job_id = ?", (duplicate,))


def _move_alerts(db, target, duplicate):
    rows = db.execute("""SELECT * FROM alert_outbox WHERE job_id IN (?, ?)
                         ORDER BY (status = 'sent') DESC, (status = 'pending') DESC, created_at, job_id""",
                      (target, duplicate)).fetchall()
    if len(rows) == 2:
        archived = rows[1]
        db.execute("INSERT INTO merged_alerts(job_id, original_job_id, snapshot) VALUES (?, ?, ?)",
                   (target, archived["job_id"], json.dumps(dict(archived))))
        db.execute("DELETE FROM alert_outbox WHERE job_id = ?", (archived["job_id"],))
    db.execute("UPDATE alert_outbox SET job_id = ? WHERE job_id = ?", (target, duplicate))


def _move_overrides(db, target, duplicate):
    other = db.execute("SELECT label, note FROM fit_overrides WHERE job_id = ?", (duplicate,)).fetchone()
    if other is None:
        return
    current = db.execute("SELECT label, note FROM fit_overrides WHERE job_id = ?", (target,)).fetchone()
    if current is None:
        db.execute("UPDATE fit_overrides SET job_id = ? WHERE job_id = ?", (target, duplicate))
        return
    labels = {value for value in (current["label"], other["label"]) if value}
    notes = list(dict.fromkeys(note for note in (current["note"], other["note"]) if note))
    if len(labels) > 1:
        notes.insert(0, "Previous fit labels: " + ", ".join(sorted(labels)))
    label = "review" if len(labels) > 1 else next(iter(labels), "")
    db.execute("UPDATE fit_overrides SET label = ?, note = ? WHERE job_id = ?",
               (label, "\n\n".join(notes), target))
    db.execute("DELETE FROM fit_overrides WHERE job_id = ?", (duplicate,))


def _merge_job(db, target, duplicate):
    for table in ("stage_events", "posting_aliases", "application_drafts", "application_followups", "merged_alerts", "job_redirects"):
        db.execute(f"UPDATE {table} SET job_id = ? WHERE job_id = ?", (target, duplicate))
    db.execute("""
        INSERT INTO source_jobs(source_id, job_id, external_id, url, last_seen, misses, location, description)
        SELECT source_id, ?, external_id, url, last_seen, misses, location, description
        FROM source_jobs WHERE job_id = ?
        ON CONFLICT(source_id, job_id) DO UPDATE SET
            external_id = excluded.external_id, url = excluded.url, last_seen = excluded.last_seen,
            misses = excluded.misses, location = excluded.location, description = excluded.description
        WHERE excluded.last_seen > source_jobs.last_seen OR
              (excluded.last_seen = source_jobs.last_seen AND excluded.misses < source_jobs.misses)
    """, (target, duplicate))
    db.execute("DELETE FROM source_jobs WHERE job_id = ?", (duplicate,))
    db.execute("""
        INSERT OR IGNORE INTO fit_results(job_id, input_key, digest, model, report, created_at)
        SELECT ?, input_key, digest, model, report, created_at FROM fit_results WHERE job_id = ?
    """, (target, duplicate))
    db.execute("DELETE FROM fit_results WHERE job_id = ?", (duplicate,))
    _keep_one(db, "fit_requests", "requested_at DESC", target, duplicate)
    _keep_one(db, "pilot_observations", "seen_at", target, duplicate)
    _keep_one(db, "alert_candidates", "first_seen", target, duplicate)
    _move_overrides(db, target, duplicate)
    _move_alerts(db, target, duplicate)
    db.execute("INSERT INTO job_redirects(old_id, job_id) VALUES (?, ?)", (duplicate, target))
    db.execute("DELETE FROM jobs WHERE id = ?", (duplicate,))


def migrate_official_identities(db, url_alias):
    recognized = defaultdict(set)
    for row in db.execute("""SELECT id, url FROM jobs UNION ALL
                             SELECT job_id, external_id FROM posting_aliases WHERE source = ?""", (url_alias,)):
        if key := official_application_key(urlsplit(row["url"])):
            recognized[row["id"]].add(key)
    groups = defaultdict(list)
    ambiguous = set()
    for job_id, keys in recognized.items():
        if len(keys) == 1:
            groups[next(iter(keys))].append(job_id)
        else:
            ambiguous.update(keys)
    changed = []
    for key, ids in sorted(groups.items()):
        if key in ambiguous:
            continue
        ids.sort()
        target = ids[0]
        entries = [db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone() for job_id in ids]
        for duplicate in ids[1:]:
            _merge_job(db, target, duplicate)
        if len(ids) > 1:
            ordered = sorted(entries, key=lambda row: (row["source"] != "manual", row["last_seen"]), reverse=True)
            newest = ordered[0]
            stage = db.execute("SELECT stage FROM stage_events WHERE job_id = ? ORDER BY id DESC LIMIT 1",
                               (target,)).fetchone()
            fields = [next((row[field] for row in ordered if row[field]), "") for field in
                      ("location", "description", "external_id", "posted_at", "deadline")]
            db.execute("""
                UPDATE jobs SET title = ?, company = ?, url = ?, source = ?, location = ?, description = ?,
                    external_id = ?, posted_at = ?, deadline = ?, first_seen = ?, last_seen = ?, stage = ?,
                    archived = ?, job_type = ? WHERE id = ?
            """, (newest["title"], newest["company"], newest["url"], newest["source"], *fields,
                  min(row["first_seen"] for row in entries), max(row["last_seen"] for row in entries),
                  stage[0] if stage else next((row["stage"] for row in entries if row["stage"] != "new"), "new"),
                  max(row["archived"] for row in entries),
                  next((row["job_type"] for row in ordered if row["job_type"] != "unknown"), "unknown"), target))
            changed.append(target)
        db.execute("UPDATE jobs SET identity = ? WHERE id = ?", (key, target))
        db.execute("INSERT OR IGNORE INTO posting_aliases VALUES (?, ?, ?)", (url_alias, key, target))
    return changed
