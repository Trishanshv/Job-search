from dataclasses import replace
from datetime import datetime, timedelta, timezone
import io
import json

import pytest

from job_search.coverage import normalize_workable
from job_search.db import Store
from job_search.discovery import Scan, Source
from job_search.greenhouse import SourceError
from job_search.matching import assess
from job_search.models import Posting
from job_search.monitor import deliver_pending, publish, run_cycle, worker_lock


def vacancy(source, external_id, *, url=None, location="Pune, India"):
    return Posting(
        title="Backend Software Engineer Intern",
        company=source.company,
        url=url or f"https://example.com/careers?jobId={external_id}",
        location=location,
        description="Private pasted fixture description.",
        source=source.key,
        external_id=external_id,
        job_type="internship",
    )


def start_monitor(tmp_path, *, enabled=True):
    store = Store(tmp_path / "workspace.sqlite3")
    store.initialize()
    if enabled:
        store.configure_monitor("job-search-fixture-topic", True, interval_minutes=5)
    source = Source("greenhouse", "example", "Example Labs")
    return store, source, store.save_source(source)


def test_career_page_alerts_after_first_nonempty_scan_without_closing(tmp_path):
    from job_search.monitor import _selected_sources

    store, _, _ = start_monitor(tmp_path)
    source = Source("careerpage", "https://example.org/careers/", "Labs")
    sid = store.save_source(source)
    store.record_scan(sid, Scan([], confirmed_empty=True))
    assert sid not in store.alert_baselines()
    message = "Career page found 1 postings. Sightings only."
    store.record_scan(sid, Scan([vacancy(source, "old")], False, message))
    assert sid in store.alert_baselines() and not store.outbox()
    now = datetime.now(timezone.utc)
    assert sid not in _selected_sources(store, now + timedelta(minutes=29), 5, False)
    assert sid in _selected_sources(store, now + timedelta(minutes=31), 5, False)
    for _ in range(2):
        store.record_scan(sid, Scan([vacancy(source, "new")], True, message))
    assert len(store.outbox()) == 1
    assert {job["listing_state"] for job in store.list_jobs()} == {"open"}


def test_only_new_matching_postings_after_complete_baseline_are_queued(tmp_path):
    store, source, source_id = start_monitor(tmp_path)
    earlier = vacancy(source, "2")
    baseline = vacancy(source, "1")
    store.record_scan(source_id, Scan([earlier], complete=False))
    assert store.outbox() == []
    store.record_scan(source_id, Scan([baseline, earlier]))
    assert store.outbox() == []

    new_match = vacancy(source, "3")
    unknown = vacancy(source, "4", location="Remote")
    foreign = vacancy(source, "5", location="Remote (US only)")
    store.record_scan(source_id, Scan([new_match, earlier, unknown, foreign], complete=False))
    job = next(job for job in store.list_jobs() if job["url"] == new_match.url)
    alert, = store.outbox()
    assert alert["job_id"] == job["id"]
    assert alert["status"] == "pending"
    assert alert["attempts"] == 0

    store.record_scan(source_id, Scan([earlier, new_match, unknown, foreign]))
    assert len(store.outbox()) == 1


def test_cross_source_alert_deduplication_and_pending_work_survive_restart(tmp_path):
    store, greenhouse, greenhouse_id = start_monitor(tmp_path)
    lever = Source("lever", "example", "Example Labs")
    lever_id = store.save_source(lever)
    store.record_scan(greenhouse_id, Scan([vacancy(greenhouse, "gh-old")]))
    store.record_scan(lever_id, Scan([vacancy(lever, "lever-old")]))
    vacancy_url = "https://example.com/careers?jobId=200"
    store.record_scan(greenhouse_id, Scan([vacancy(greenhouse, "new-gh", url=vacancy_url)]))
    store.record_scan(lever_id, Scan([vacancy(lever, "new-lever", url=vacancy_url + "&utm_source=lever")]))

    restarted = Store(store.path)
    restarted.initialize()
    alert, = restarted.outbox()
    application = restarted.get_job(alert["job_id"])
    assert application["url"].split("&", 1)[0] == vacancy_url
    assert alert["status"] == "pending"
    assert restarted.monitor_settings()["enabled"]


def test_workable_positive_baseline_enables_alerts_without_implying_closure(tmp_path):
    store, _, _ = start_monitor(tmp_path)
    source = Source("workable", "example", "Example Labs")
    source_id = store.save_source(source)

    def widget(code):
        return normalize_workable(source.token, source.company, {"jobs": [{
            "shortcode": code,
            "title": "Software Engineer Intern",
            "url": f"https://apply.workable.com/example/j/{code}/",
            "city": "Bengaluru",
            "country": "India",
            "employment_type": "Full-time",
            "telecommuting": False,
        }]})

    store.record_scan(source_id, widget("AAAA000001"))
    earlier, = store.list_jobs()
    assert store.outbox() == []

    for _ in range(2):
        store.record_scan(source_id, widget("AAAA000002"))

    alert, = store.outbox()
    assert alert["status"] == "pending"
    assert store.get_job(alert["job_id"])["url"].endswith("/AAAA000002/")
    assert store.get_job(earlier["id"])["listing_state"] == "open"


def test_retry_waits_until_due_and_then_marks_alert_as_sent(tmp_path, monkeypatch):
    store, source, source_id = start_monitor(tmp_path)
    store.record_scan(source_id, Scan([vacancy(source, "old")]))
    new = vacancy(source, "new")
    store.record_scan(source_id, Scan([new]))
    calls = []

    def publish(topic, title, message, url):
        calls.append((topic, title, message, url))
        if len(calls) == 1:
            raise OSError("Temporary ntfy failure")
        return "fixture-message-id"

    monkeypatch.setattr("job_search.monitor.publish", publish)
    now = datetime.now(timezone.utc)
    deliver_pending(store, now=now)
    alert, = store.outbox()
    assert alert["status"] == "pending"
    assert alert["attempts"] == 1
    assert "failed" in alert["last_error"].lower()
    retry_at = datetime.fromisoformat(alert["next_at"])
    assert retry_at > now
    deliver_pending(store, now=retry_at - timedelta(seconds=1))
    assert len(calls) == 1

    restarted = Store(store.path)
    restarted.initialize()
    deliver_pending(restarted, now=retry_at + timedelta(seconds=1))
    deliver_pending(restarted, now=retry_at + timedelta(seconds=2))
    sent, = restarted.outbox()
    assert sent["status"] == "sent"
    assert len(calls) == 2
    assert calls[1][0] == "job-search-fixture-topic"
    assert new.title in calls[1][1]
    assert "Private pasted fixture description." not in calls[1][2]
    assert calls[1][3] == new.url


def test_run_cycle_obeys_pause_lock_and_interval(tmp_path, monkeypatch):
    store, source, source_id = start_monitor(tmp_path, enabled=False)
    calls = []

    def fetch(current_source):
        calls.append(current_source.key)
        return Scan([vacancy(current_source, "fixture")])

    monkeypatch.setattr("job_search.monitor.fetch_source", fetch)
    assert not store.monitor_settings()["enabled"]
    assert not run_cycle(store)
    assert not run_cycle(store, force=True)
    assert calls == []

    store.configure_monitor("job-search-fixture-topic", True, interval_minutes=5)
    with worker_lock(store.path) as acquired:
        assert acquired
        assert not run_cycle(store)
        assert calls == []

    assert any(result[0] == source_id for result in run_cycle(store, force=True))
    assert source.key in calls
    before = calls.copy()
    run_cycle(store)
    assert calls == before


def test_pause_does_not_send_or_drop_pending_alerts(tmp_path, monkeypatch):
    store, source, source_id = start_monitor(tmp_path)
    original = vacancy(source, "original")
    new = vacancy(source, "new")
    store.record_scan(source_id, Scan([original]))
    store.record_scan(source_id, Scan([original, new]))
    transmitted = []
    monkeypatch.setattr("job_search.monitor.publish", lambda *payload: transmitted.append(payload) or "fake-id")

    store.configure_monitor("job-search-fixture-topic", False, interval_minutes=5)
    deliver_pending(store, now=datetime.now(timezone.utc))
    assert transmitted == []
    alert, = store.outbox()
    assert alert["status"] == "pending"
    assert alert["attempts"] == 0


def test_possible_closure_holds_alert_then_confirmed_closure_expires_it(tmp_path, monkeypatch):
    store, source, source_id = start_monitor(tmp_path)
    original = vacancy(source, "original")
    new = vacancy(source, "new")
    store.record_scan(source_id, Scan([original]))
    store.record_scan(source_id, Scan([original, new]))
    transmitted = []
    monkeypatch.setattr("job_search.monitor.publish", lambda *payload: transmitted.append(payload) or "fake-id")

    store.record_scan(source_id, Scan([original]))
    deliver_pending(store, now=datetime.now(timezone.utc))
    alert, = store.outbox()
    assert store.get_job(alert["job_id"])["listing_state"] == "possibly_closed"
    assert alert["status"] == "pending"
    assert alert["attempts"] == 0
    assert transmitted == []

    store.record_scan(source_id, Scan([original]))
    deliver_pending(store, now=datetime.now(timezone.utc) + timedelta(days=1))
    alert, = store.outbox()
    assert store.get_job(alert["job_id"])["listing_state"] == "closed"
    assert alert["status"] == "expired"
    assert alert["attempts"] == 0
    assert transmitted == []


def test_ntfy_publish_posts_structured_json_and_preserves_click_url(monkeypatch):
    click_url = "https://example.com/careers?jobId=901&location=IN"
    sent = []

    def urlopen(request, timeout):
        assert request.full_url == "https://ntfy.sh"
        assert request.get_method() == "POST"
        assert request.get_header("Content-type") == "application/json"
        assert timeout > 0
        sent.append(json.loads(request.data))
        return io.BytesIO(b'{"id":"ack-fixture"}')

    monkeypatch.setattr("job_search.monitor.urlopen", urlopen)
    assert publish("job-search-fixture-topic", "New internship", "Example Labs", click_url) == "ack-fixture"
    notification, = sent
    assert notification["topic"] == "job-search-fixture-topic"
    assert notification["message"] == "Example Labs"
    assert notification["click"] == click_url


def test_cycle_continues_after_one_source_failure_then_applies_backoff(tmp_path, monkeypatch):
    store, failing, failing_id = start_monitor(tmp_path)
    healthy = Source("lever", "example-healthy", "Healthy Labs")
    healthy_id = store.save_source(healthy)
    found = []

    def fetch(current):
        found.append(current.key)
        if current.key == failing.key:
            raise SourceError("Synthetic provider outage")
        return Scan([vacancy(current, current.token)])

    monkeypatch.setattr("job_search.monitor.fetch_source", fetch)
    before_due = (datetime.now(timezone.utc) - timedelta(minutes=6)).isoformat(timespec="seconds")
    with monkeypatch.context() as clock:
        clock.setattr("job_search.db.timestamp", lambda: before_due)
        first = dict(run_cycle(store, force=True))
    assert first[failing_id] == "failed"
    assert first[healthy_id] == "complete"
    assert store.source_runs(failing_id)[0]["message"] == "Synthetic provider outage"

    found.clear()
    second = dict(run_cycle(store))
    assert healthy_id in second
    assert failing_id not in second
    assert failing.key not in found


def test_cold_source_crosspost_cannot_hide_alert_from_warmed_source(tmp_path, monkeypatch):
    store, _, _ = start_monitor(tmp_path)
    cold = Source("ashby", "cold-example", "AAA New Board")
    warm = Source("lever", "warm-example", "ZZZ Existing Board")
    cold_id = store.save_source(cold)
    warm_id = store.save_source(warm)
    store.record_scan(warm_id, Scan([vacancy(warm, "earlier")]))
    url = "https://example.com/careers?jobId=781"
    sent = []

    def fetch(source):
        if source == warm:
            return Scan([vacancy(warm, "live", url=url)])
        if source == cold:
            return Scan([vacancy(cold, "crosspost", url=url + "&utm_campaign=new-board")])
        return Scan([], complete=False)

    monkeypatch.setattr("job_search.monitor.fetch_source", fetch)
    monkeypatch.setattr("job_search.monitor.publish", lambda *args: sent.append(args) or "fake-id")
    results = dict(run_cycle(store, force=True))

    assert results[cold_id] == results[warm_id] == "complete"
    alert, = store.outbox()
    assert alert["status"] == "sent"
    assert len(sent) == 1
    assert sent[0][3].split("&", 1)[0] == url


def test_ist_date_only_deadline_remains_actionable_through_its_last_minute(tmp_path, monkeypatch):
    store, source, source_id = start_monitor(tmp_path)
    instant = datetime(2026, 12, 11, 18, 28, tzinfo=timezone.utc)
    monkeypatch.setattr("job_search.db.timestamp", lambda: instant.isoformat(timespec="seconds"))
    baseline = vacancy(source, "baseline")
    store.record_scan(source_id, Scan([baseline]))
    eligible = replace(vacancy(source, "eligible"), deadline="2026-12-11")
    expired = replace(vacancy(source, "expired"), deadline="2026-12-10")
    stale_timestamp = replace(vacancy(source, "stale-timestamp"),
                              deadline="2026-12-11T23:57:00+05:30")
    store.record_scan(source_id, Scan([baseline, eligible, expired, stale_timestamp]))
    ids = {row["external_id"]: row["id"] for row in store.list_jobs()}
    assert [alert["job_id"] for alert in store.outbox()] == [ids["eligible"]]

    calls = []
    monkeypatch.setattr("job_search.monitor.publish", lambda *args: calls.append(args) or "fixture-id")
    deliver_pending(store, now=instant + timedelta(minutes=1))
    assert [call[3] for call in calls] == [eligible.url]


def test_timezone_deadline_can_expire_between_scan_and_push(tmp_path, monkeypatch):
    store, source, source_id = start_monitor(tmp_path)
    instant = datetime(2026, 12, 11, 8, tzinfo=timezone.utc)
    monkeypatch.setattr("job_search.db.timestamp", lambda: instant.isoformat(timespec="seconds"))
    baseline = vacancy(source, "baseline")
    store.record_scan(source_id, Scan([baseline]))
    closing = replace(vacancy(source, "closing"), deadline="2026-12-11T13:35:00+05:30")
    store.record_scan(source_id, Scan([baseline, closing]))
    assert store.outbox()[0]["status"] == "pending"

    calls = []
    monkeypatch.setattr("job_search.monitor.publish", lambda *args: calls.append(args) or "fixture-id")
    deliver_pending(store, now=instant + timedelta(minutes=6))
    assert store.outbox()[0]["status"] == "expired"
    assert calls == []


def test_recent_review_match_transition_sends_once_without_alerting_historical_baseline(tmp_path, monkeypatch):
    store, source, source_id = start_monitor(tmp_path)
    instant = datetime.now(timezone.utc).replace(microsecond=0)
    monkeypatch.setattr("job_search.db.timestamp", lambda: instant.isoformat(timespec="seconds"))
    historical = vacancy(source, "historical", location="Remote")
    store.record_scan(source_id, Scan([historical]))
    new = vacancy(source, "new-review", location="Remote")
    store.record_scan(source_id, Scan([historical, new]))
    assert store.outbox() == []

    historical = replace(historical, location="Pune, India")
    new = replace(new, location="Remote / India")
    store.record_scan(source_id, Scan([historical, new]))
    new_id = next(row["id"] for row in store.list_jobs() if row["external_id"] == new.external_id)
    assert [alert["job_id"] for alert in store.outbox()] == [new_id]
    calls = []
    monkeypatch.setattr("job_search.monitor.publish", lambda *args: calls.append(args) or "fixture-id")

    deliver_pending(store, now=instant)
    store.record_scan(source_id, Scan([historical, new]))
    deliver_pending(store, now=instant)
    assert [call[3] for call in calls] == [new.url]
    alert, = store.outbox()
    assert alert["status"] == "sent"


@pytest.mark.parametrize("vague_first", [False, True])
def test_vague_crosspost_preserves_india_match_and_alert_in_both_scan_orders(
    tmp_path, monkeypatch, vague_first,
):
    store, primary, primary_id = start_monitor(tmp_path)
    secondary = Source("lever", "example-evidence", "Example Labs")
    secondary_id = store.save_source(secondary)
    store.record_scan(primary_id, Scan([vacancy(primary, "baseline-primary")]))
    store.record_scan(secondary_id, Scan([vacancy(secondary, "baseline-secondary")]))
    link = "https://example.com/careers?jobId=1234"
    strong = vacancy(primary, "official", url=link, location="Pune, India")
    vague = vacancy(secondary, "vague", url=link + "&utm_source=duplicate", location="Remote")
    scans = [(primary_id, strong), (secondary_id, vague)]
    for source_id, posting in reversed(scans) if vague_first else scans:
        store.record_scan(source_id, Scan([posting]))

    jobs = [job for job in store.list_jobs() if job["url"].split("&", 1)[0] == link]
    job, = jobs
    assert "Pune" in job["location"] and "India" in job["location"]
    assert {source["location"] for source in store.job_sources(job["id"])} == {"Pune, India", "Remote"}
    calls = []
    monkeypatch.setattr("job_search.monitor.publish", lambda *args: calls.append(args) or "fixture-id")
    deliver_pending(store)
    assert [call[3].split("&", 1)[0] for call in calls] == [link]
    assert [alert["status"] for alert in store.outbox()] == ["sent"]


@pytest.mark.parametrize("restriction_first", [False, True])
def test_conflicting_crosspost_restrictions_remain_visible_but_no_push_is_sent(
    tmp_path, monkeypatch, restriction_first,
):
    store, primary, primary_id = start_monitor(tmp_path)
    secondary = Source("lever", "example-conflict", "Example Labs")
    secondary_id = store.save_source(secondary)
    store.record_scan(primary_id, Scan([vacancy(primary, "baseline-local")]))
    store.record_scan(secondary_id, Scan([vacancy(secondary, "baseline-foreign")]))
    link = "https://example.com/careers?jobId=9001"
    local = vacancy(primary, "local", url=link, location="Remote / India")
    foreign = vacancy(secondary, "foreign", url=link, location="Remote / United States only")
    scans = [(primary_id, local), (secondary_id, foreign)]
    for source_id, posting in reversed(scans) if restriction_first else scans:
        store.record_scan(source_id, Scan([posting]))

    job, = [job for job in store.list_jobs() if job["url"] == link]
    assert {source["location"] for source in store.job_sources(job["id"])} == {
        "Remote / India", "Remote / United States only",
    }
    assert assess(job, store.get_preferences()).status == "review"
    calls = []
    monkeypatch.setattr("job_search.monitor.publish", lambda *args: calls.append(args) or "fixture-id")
    deliver_pending(store)
    assert calls == []


def test_stale_review_match_transition_does_not_send_a_new_alert(tmp_path, monkeypatch):
    store, source, source_id = start_monitor(tmp_path)
    current = datetime.now(timezone.utc).replace(microsecond=0)
    instant = current - timedelta(days=30)
    monkeypatch.setattr("job_search.db.timestamp", lambda: instant.isoformat(timespec="seconds"))
    old = vacancy(source, "baseline")
    delayed = vacancy(source, "delayed", location="Remote")
    store.record_scan(source_id, Scan([old]))
    store.record_scan(source_id, Scan([old, delayed]))

    instant = current
    store.record_scan(source_id, Scan([old, replace(delayed, location="Remote / India")]))
    assert store.outbox() == []


@pytest.mark.parametrize("secondary_first", [False, True])
def test_two_indian_locations_keep_both_sightings_and_remain_eligible(
    tmp_path, monkeypatch, secondary_first,
):
    store, primary, primary_id = start_monitor(tmp_path)
    secondary = Source("lever", "example-cities", "Example Labs")
    secondary_id = store.save_source(secondary)
    store.record_scan(primary_id, Scan([vacancy(primary, "baseline-primary")]))
    store.record_scan(secondary_id, Scan([vacancy(secondary, "baseline-secondary")]))
    link = "https://example.com/careers?jobId=710"
    pune = vacancy(primary, "primary", url=link, location="Pune, Maharashtra, India")
    bengaluru = vacancy(secondary, "secondary", url=link, location="Bengaluru, Karnataka")
    scans = [(primary_id, pune), (secondary_id, bengaluru)]
    for source_id, posting in reversed(scans) if secondary_first else scans:
        store.record_scan(source_id, Scan([posting]))

    job, = [job for job in store.list_jobs() if job["url"] == link]
    assert {source["location"] for source in store.job_sources(job["id"])} == {
        pune.location, bengaluru.location,
    }
    assert assess(job, store.get_preferences()).status == "match"
    sent = []
    monkeypatch.setattr("job_search.monitor.publish", lambda *args: sent.append(args) or "fixture-id")
    deliver_pending(store)
    assert len(sent) == 1


def test_pending_alert_survives_temporary_review_and_sends_after_correction(tmp_path, monkeypatch):
    store, primary, primary_id = start_monitor(tmp_path)
    secondary = Source("lever", "example-delayed-correction", "Example Labs")
    secondary_id = store.save_source(secondary)
    instant = datetime.now(timezone.utc).replace(microsecond=0)
    monkeypatch.setattr("job_search.db.timestamp", lambda: instant.isoformat(timespec="seconds"))
    store.record_scan(primary_id, Scan([vacancy(primary, "baseline-primary")]))
    store.record_scan(secondary_id, Scan([vacancy(secondary, "baseline-secondary")]))
    link = "https://example.com/careers?jobId=713"
    india = vacancy(primary, "primary", url=link, location="Remote / India")
    disputed = vacancy(secondary, "secondary", url=link, location="Remote / United States only")
    store.record_scan(primary_id, Scan([india]))
    store.record_scan(secondary_id, Scan([disputed]))
    job, = [job for job in store.list_jobs() if job["url"] == link]
    assert assess(job, store.get_preferences()).status == "review"

    sent = []
    monkeypatch.setattr("job_search.monitor.publish", lambda *args: sent.append(args) or "fixture-id")
    deliver_pending(store, now=instant)
    alert, = store.outbox()
    assert alert["status"] == "pending"
    assert sent == []
    retry_at = datetime.fromisoformat(alert["next_at"])
    assert retry_at > instant

    instant += timedelta(seconds=1)
    store.record_scan(secondary_id, Scan([replace(disputed, location="Remote / India")]))
    assert assess(store.get_job(job["id"]), store.get_preferences()).status == "match"
    deliver_pending(store, now=retry_at)
    deliver_pending(store, now=retry_at + timedelta(seconds=1))
    assert [call[3] for call in sent] == [link]
    assert [alert["status"] for alert in store.outbox()] == ["sent"]
