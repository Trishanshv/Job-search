from datetime import datetime, timedelta, timezone
from math import isfinite
from statistics import median


def _clock(now):
    now = datetime.now(timezone.utc) if now is None else now
    if now.utcoffset() is None:
        raise ValueError("Use a timezone-aware pilot timestamp.")
    return now.astimezone(timezone.utc).replace(microsecond=0)


def start_pilot(store, now=None):
    with store._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        instant = _clock(now)
        db.execute("""INSERT OR IGNORE INTO pilot_window(id, start_at, end_at)
                      VALUES (1, ?, ?)""", (instant.isoformat(), (instant + timedelta(days=7)).isoformat()))
    return pilot_summary(store, now=instant)


def log_sample(store, kind, result="", minutes=None, now=None):
    if kind in {"manual", "app"}:
        try:
            minutes = float(minutes)
        except (ValueError, TypeError) as error:
            raise ValueError("Enter the time spent in minutes.") from error
        if result or not isfinite(minutes) or not 0 < minutes <= 1440:
            raise ValueError("Enter a duration greater than zero and at most 1,440 minutes.")
    elif minutes not in (None, "") or (kind, result) not in {
        ("coverage", "found"), ("coverage", "missed"), ("duplicate", "observed"),
    }:
        raise ValueError("Choose a valid pilot observation.")
    else:
        minutes = None
    with store._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        instant = _clock(now).isoformat()
        if not db.execute(
            "SELECT 1 FROM pilot_window WHERE start_at <= ? AND ? < end_at", (instant, instant)
        ).fetchone():
            raise ValueError("Record samples during the active seven-day pilot.")
        db.execute("INSERT INTO pilot_samples(kind, result, minutes, logged_at) VALUES (?, ?, ?, ?)",
                   (kind, result, minutes, instant))


def pilot_summary(store, now=None):
    instant = _clock(now).isoformat()
    summary = dict(state="not_started", start=None, end=None, sources=[], sent=0,
                   latency_median_seconds=None, manual_median_minutes=None, app_median_minutes=None,
                   manual_samples=0, app_samples=0, coverage_found=0, coverage_missed=0, duplicate_reports=0)
    with store._connect() as db:
        db.execute("BEGIN")
        window = db.execute("SELECT start_at, end_at FROM pilot_window WHERE id = 1").fetchone()
        if window is None:
            return summary
        start, end = window
        summary.update(state="elapsed" if instant >= end else "running", start=start, end=end)
        bounds = (start, end, instant)
        summary["sources"] = [dict(row) for row in db.execute("""
            WITH runs AS (
                SELECT source_id, sum(status = 'complete') AS complete, sum(status = 'partial') AS partial,
                       sum(status = 'failed') AS failed FROM source_runs
                WHERE checked_at >= ? AND checked_at < ? AND checked_at <= ? GROUP BY source_id
            ), leads AS (
                SELECT source_id, count(*) AS discovered, sum(relevant) AS relevant FROM pilot_observations
                WHERE seen_at >= ? AND seen_at < ? AND seen_at <= ? GROUP BY source_id
            )
            SELECT s.id, s.company, s.provider, coalesce(r.complete, 0) AS complete,
                   coalesce(r.partial, 0) AS partial, coalesce(r.failed, 0) AS failed,
                   coalesce(l.discovered, 0) AS discovered, coalesce(l.relevant, 0) AS relevant
            FROM sources s LEFT JOIN runs r ON r.source_id = s.id LEFT JOIN leads l ON l.source_id = s.id
            ORDER BY relevant DESC, s.company COLLATE NOCASE, s.provider
        """, bounds * 2)]
        alerts = db.execute("""
            SELECT p.seen_at, a.next_at FROM pilot_observations p JOIN alert_outbox a ON p.job_id = a.job_id
            WHERE a.status = 'sent' AND a.message_id != ''
              AND a.next_at >= p.seen_at AND a.next_at >= ? AND a.next_at < ? AND a.next_at <= ?
        """, bounds).fetchall()
        samples = db.execute("""
            SELECT kind, result, minutes FROM pilot_samples WHERE logged_at >= ? AND logged_at < ? AND logged_at <= ?
        """, bounds).fetchall()
    summary["sent"] = len(alerts)
    if alerts:
        summary["latency_median_seconds"] = median(
            (datetime.fromisoformat(sent) - datetime.fromisoformat(seen)).total_seconds() for seen, sent in alerts
        )
    for kind in ("manual", "app"):
        times = [item["minutes"] for item in samples if item["kind"] == kind]
        summary[f"{kind}_samples"] = len(times)
        if times:
            summary[f"{kind}_median_minutes"] = median(times)
    for result in ("found", "missed"):
        summary[f"coverage_{result}"] = sum(item["kind"] == "coverage" and item["result"] == result for item in samples)
    summary["duplicate_reports"] = sum(item["kind"] == "duplicate" for item in samples)
    return summary
