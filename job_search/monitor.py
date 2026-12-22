from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request

from .db import timestamp
from .deadlines import deadline_passed
from .discovery import fetch_source
from .greenhouse import SourceError, urlopen
from .matching import assess
from .models import posting_key


class PushError(RuntimeError):
    """The push service did not acknowledge a notification."""


@contextmanager
def worker_lock(database, purpose="monitor"):
    database = Path(database).resolve()
    path = database.with_name(database.name + f".{purpose}.lock")
    with path.open("a+b") as handle:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            lock = lambda: msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            unlock = lambda: msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            lock = lambda: fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            unlock = lambda: fcntl.flock(handle, fcntl.LOCK_UN)
        try:
            lock()
        except (PermissionError, BlockingIOError, OSError) as error:
            if error.errno not in {11, 13, 33, 36}:
                raise
            yield False
            return
        try:
            yield True
        finally:
            handle.seek(0)
            unlock()


def publish(topic, title, message, url):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{20,64}", topic):
        raise PushError("Set a valid ntfy topic.")
    posting_key(url)
    data = json.dumps({"topic": topic, "title": title[:180], "message": message[:500], "click": url,
                       "tags": ["briefcase"], "priority": 4}).encode()
    request = Request("https://ntfy.sh", data=data, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urlopen(request, timeout=12) as response:
            payload = json.loads(response.read(32_768))
            identifier = payload.get("id")
            if not isinstance(identifier, str) or not identifier:
                raise PushError("ntfy did not acknowledge the notification.")
            return identifier
    except HTTPError as error:
        raise PushError(f"ntfy returned HTTP {error.code}.") from error
    except (URLError, OSError, ValueError, AttributeError) as error:
        raise PushError("ntfy could not be reached or returned an invalid response.") from error


def publish_test(store):
    topic = store.monitor_settings()["topic"]
    example = next((job for job in store.list_jobs() if job["url"] and job["listing_state"] == "open"), None)
    link = example["url"] if example else "https://docs.ntfy.sh/subscribe/phone/"
    message = ("Tap to open a posting from your workspace." if example else
               "Your Job Search notifications can reach this topic.")
    return publish(topic, "Job Search phone test", message, link)


def deliver_pending(store, now=None):
    settings = store.monitor_settings()
    if not settings["enabled"] or not settings["topic"]:
        return 0
    now = now or datetime.now(timezone.utc)
    due = now.isoformat(timespec="seconds")
    cutoff = (now - timedelta(hours=48)).isoformat(timespec="seconds")
    preferences = store.get_preferences()
    sent = 0
    for queued in store.due_alerts(due, cutoff):
        current = store.monitor_settings()
        if not current["enabled"] or current["topic"] != settings["topic"]:
            break
        job_id = queued["job_id"]
        job = store.get_job(job_id)
        if not job or job["archived"] or not job["url"] or deadline_passed(job["deadline"], now):
            store.update_alert(job_id, "expired", due, "Posting unavailable or past its deadline.", attempted=False)
            continue
        assessment = assess(job, preferences, now=now)
        if job["listing_state"] == "possibly_closed" or assessment.status == "review":
            reason = ("Waiting for the next source check." if job["listing_state"] == "possibly_closed"
                      else "Waiting for clear eligibility evidence.")
            store.update_alert(job_id, "pending", (now + timedelta(minutes=5)).isoformat(timespec="seconds"),
                               reason, attempted=False)
            continue
        if assessment.status != "match":
            store.update_alert(job_id, "expired", due, "Posting closed or no longer matches.", attempted=False)
            continue
        try:
            identifier = publish(settings["topic"], job["title"],
                                 f"{job['company']} · {job['location']}", job["url"])
        except (OSError, PushError, ValueError):
            minutes = min(180, 5 * (2 ** min(queued["attempts"], 6)))
            retry_at = (now + timedelta(minutes=minutes)).isoformat(timespec="seconds")
            store.update_alert(job_id, "pending", retry_at, "Push failed. Another attempt is scheduled.")
            break
        store.update_alert(job_id, "sent", timestamp(), message_id=identifier)
        sent += 1
    return sent


MIN_INTERVALS = {"smartrecruiters": 15, "keka": 15, "workday": 30, "careerpage": 30}


def _selected_sources(store, now, interval, force):
    for item in store.list_sources():
        if force or not item["checked_at"]:
            yield item["id"]
            continue
        base_interval = max(interval, MIN_INTERVALS.get(item["provider"], 0))
        wait = base_interval
        if item["status"] == "failed":
            streak = 0
            for run in store.source_runs(item["id"]):
                if run["status"] != "failed":
                    break
                streak += 1
            wait = min(240, base_interval * (2 ** min(streak, 5)))
        if now >= datetime.fromisoformat(item["checked_at"]) + timedelta(minutes=wait):
            yield item["id"]


def _fetch(store, source_id, read_source):
    try:
        return read_source(store.get_source(source_id)), ""
    except (SourceError, ValueError, OSError) as error:
        return None, str(error)


def scan_sources(store, source_ids, read_source):
    baselines = store.alert_baselines()
    ordered = sorted(source_ids, key=lambda source_id: source_id not in baselines)
    with ThreadPoolExecutor(max_workers=4) as workers:
        scans = workers.map(lambda source_id: _fetch(store, source_id, read_source), ordered)
        for source_id, (scan, error) in zip(ordered, scans):
            try:
                if scan is None:
                    raise SourceError(error)
                store.record_scan(source_id, scan)
                status = store.source_runs(source_id)[0]["status"]
            except (SourceError, ValueError) as problem:
                store.record_failure(source_id, str(problem))
                status = "failed"
            yield source_id, status


def run_cycle(store, force=False):
    with worker_lock(store.path) as acquired:
        if not acquired:
            return []
        start = timestamp()
        settings = store.monitor_settings()
        if not settings["enabled"]:
            store.save_cycle(start, "Paused.")
            return []
        now = datetime.now(timezone.utc)
        sources = list(_selected_sources(store, now, settings["interval_minutes"], force))
        # Send already queued alerts before refreshing slower providers.
        sent = deliver_pending(store, now)
        scanned = []
        for result in scan_sources(store, sources, fetch_source):
            scanned.append(result)
            sent += deliver_pending(store)
        errors = sum(status == "failed" for _, status in scanned)
        store.save_cycle(start, f"Checked {len(scanned)} boards. {errors} failed. Sent {sent} alerts.")
        return scanned
