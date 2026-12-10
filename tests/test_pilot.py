from datetime import datetime, timedelta, timezone

import pytest

from job_search.db import Store
from job_search.discovery import Scan, Source
from job_search.models import Posting
from job_search.pilot import log_sample, pilot_summary, start_pilot


BEGIN = datetime(2026, 12, 1, 6, tzinfo=timezone.utc)
END = BEGIN + timedelta(days=7)


@pytest.fixture
def pilot_store(tmp_path):
    store = Store(tmp_path / "workspace.sqlite3")
    store.initialize()
    return store


def test_pilot_marks_unmeasured_results_and_changes_state_at_exact_end(pilot_store):
    unstarted = pilot_summary(pilot_store, now=BEGIN)
    assert unstarted["state"] == "not_started"
    with pytest.raises(ValueError):
        log_sample(pilot_store, "coverage", "found", now=BEGIN)
    start_pilot(pilot_store, now=BEGIN)

    summary = pilot_summary(pilot_store, now=END - timedelta(seconds=1))
    assert summary["state"] == "running"
    assert datetime.fromisoformat(summary["start"]) == BEGIN
    assert datetime.fromisoformat(summary["end"]) == END
    assert summary["sent"] == 0
    assert summary["latency_median_seconds"] is None
    assert summary["manual_median_minutes"] is None
    assert summary["app_median_minutes"] is None
    assert summary["coverage_found"] == summary["coverage_missed"] == 0
    assert summary["duplicate_reports"] == 0
    assert pilot_summary(pilot_store, now=END)["state"] == "elapsed"


def test_pilot_accepts_samples_within_a_half_open_window(pilot_store):
    start_pilot(pilot_store, now=BEGIN)
    log_sample(pilot_store, "coverage", "found", now=BEGIN)
    log_sample(pilot_store, "coverage", "missed", now=END - timedelta(seconds=1))
    with pytest.raises(ValueError):
        log_sample(pilot_store, "coverage", "found", now=BEGIN - timedelta(seconds=1))
    with pytest.raises(ValueError):
        log_sample(pilot_store, "coverage", "found", now=END)

    restarted = Store(pilot_store.path)
    restarted.initialize()
    assert pilot_summary(restarted, now=END)["coverage_found"] == 1
    assert pilot_summary(restarted, now=END)["coverage_missed"] == 1


def test_restarting_existing_pilot_does_not_reset_window_or_samples(pilot_store):
    start_pilot(pilot_store, now=BEGIN)
    log_sample(pilot_store, "coverage", "found", now=BEGIN)

    summary = start_pilot(pilot_store, now=BEGIN + timedelta(days=2))

    assert datetime.fromisoformat(summary["start"]) == BEGIN
    assert datetime.fromisoformat(summary["end"]) == END
    assert summary["coverage_found"] == 1


def test_pilot_uses_only_explicit_coverage_duplicate_and_effort_samples(pilot_store):
    start_pilot(pilot_store, now=BEGIN)
    instant = BEGIN + timedelta(hours=1)
    for minutes in (8, 16):
        log_sample(pilot_store, "manual", "", minutes=minutes, now=instant)
    for minutes in (4, 8):
        log_sample(pilot_store, "app", "", minutes=minutes, now=instant)
    log_sample(pilot_store, "duplicate", "observed", now=instant)
    log_sample(pilot_store, "coverage", "found", now=instant)
    log_sample(pilot_store, "coverage", "missed", now=instant)

    result = pilot_summary(pilot_store, now=instant)
    assert result["manual_median_minutes"] == 12
    assert result["app_median_minutes"] == 6
    assert result["duplicate_reports"] == 1
    assert result["coverage_found"] == result["coverage_missed"] == 1
    assert result["sent"] == 0
    assert result["latency_median_seconds"] is None


def test_pilot_counts_provider_acknowledgments_in_window_not_pending_or_outside(
    pilot_store, monkeypatch,
):
    store = pilot_store
    source = Source("greenhouse", "example-pilot", "Example Labs")
    source_id = store.save_source(source)
    store.configure_monitor("job-search-fixture-topic", True)
    start_pilot(store, now=BEGIN)

    def scan_at(instant, posting_id):
        with monkeypatch.context() as clock:
            clock.setattr("job_search.db.timestamp", lambda: instant.isoformat(timespec="seconds"))
            job = Posting(
                "Backend Software Engineer Intern", source.company,
                f"https://example.com/jobs?jobId={posting_id}", location="Pune, India",
                source=source.key, external_id=posting_id, job_type="internship",
            )
            store.record_scan(source_id, Scan([job]))
        return next(job["id"] for job in store.list_jobs() if job["external_id"] == posting_id)

    def acknowledge(job_id, instant):
        store.update_alert(job_id, "sent", instant.isoformat(timespec="seconds"),
                           message_id=f"fixture-ack-{job_id}")

    scan_at(BEGIN - timedelta(hours=3), "baseline")
    before = scan_at(BEGIN - timedelta(hours=2), "before")
    acknowledge(before, BEGIN - timedelta(hours=1))
    inside = scan_at(BEGIN + timedelta(minutes=3), "inside")
    acknowledge(inside, BEGIN + timedelta(minutes=4, seconds=15))
    scan_at(BEGIN + timedelta(hours=3), "pending")
    at_end = scan_at(END, "at-end")
    acknowledge(at_end, END)
    summary = pilot_summary(store, now=END + timedelta(hours=1))

    assert summary["sent"] == 1
    assert summary["latency_median_seconds"] == 75
    assert summary["duplicate_reports"] == 0


def test_pilot_attributes_crossposts_once_and_only_counts_observed_window(
    pilot_store, monkeypatch,
):
    store = pilot_store
    first = Source("greenhouse", "example-first", "Example First")
    second = Source("lever", "example-second", "Example Second")
    first_id, second_id = store.save_source(first), store.save_source(second)
    start_pilot(store, now=BEGIN)

    def job(source, number, *, overlap=False, relevant=True):
        return Posting(
            "Backend Software Engineer Intern", source.company,
            f"https://example.com/jobs?jobId={number}" + ("&utm_source=other" if overlap else ""),
            location="Pune, India" if relevant else "Remote (US only)",
            source=source.key, external_id=str(number), job_type="internship",
        )

    def at(instant, callback):
        with monkeypatch.context() as clock:
            clock.setattr("job_search.db.timestamp", lambda: instant.isoformat(timespec="seconds"))
            callback()

    before = job(first, 1)
    at(BEGIN - timedelta(seconds=1), lambda: store.record_scan(first_id, Scan([before])))
    at(BEGIN, lambda: store.record_scan(first_id, Scan([before, job(first, 2), job(first, 3, relevant=False)])))
    at(BEGIN + timedelta(seconds=2), lambda: store.record_scan(second_id, Scan([
        job(second, 2, overlap=True), job(second, 4),
    ], complete=False)))
    at(BEGIN + timedelta(seconds=3), lambda: store.record_failure(second_id, "Synthetic provider timeout"))
    at(END, lambda: store.record_scan(first_id, Scan([job(first, 5)])))

    early = {row["id"]: row for row in pilot_summary(store, now=BEGIN)["sources"]}
    assert early[first_id]["discovered"] == 2
    assert early[second_id]["discovered"] == 0
    completed = {row["id"]: row for row in pilot_summary(store, now=END)["sources"]}
    assert (completed[first_id]["discovered"], completed[first_id]["relevant"]) == (2, 1)
    assert (completed[second_id]["discovered"], completed[second_id]["relevant"]) == (1, 1)
    assert (completed[first_id]["complete"], completed[second_id]["partial"], completed[second_id]["failed"]) == (1, 1, 1)


@pytest.mark.parametrize("minutes", [-5, float("nan"), float("inf")])
def test_pilot_rejects_invalid_effort_values_without_altering_report(pilot_store, minutes):
    start_pilot(pilot_store, now=BEGIN)
    with pytest.raises(ValueError):
        log_sample(pilot_store, "manual", "", minutes=minutes, now=BEGIN)
    assert pilot_summary(pilot_store, now=BEGIN)["manual_median_minutes"] is None
