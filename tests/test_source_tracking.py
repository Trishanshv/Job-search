from contextlib import closing
import sqlite3
from pathlib import Path

from job_search.db import Store
from job_search.discovery import Scan, Source
from job_search.models import Posting


def vacancy(source, external_id, *, url=None):
    return Posting(
        title="Software Engineer Intern",
        company=source.company,
        url=url or f"https://example.com/jobs?jobId={external_id}",
        location="Pune, India",
        description="Build Python services.",
        source=source.key,
        external_id=external_id,
        job_type="internship",
    )


def test_phase_one_workspace_migrates_and_preserves_history_preferences_and_identity(tmp_path):
    path = tmp_path / "workspace.sqlite"
    fixture = Path(__file__).parent / "fixtures" / "workspace_v1.sql"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(fixture.read_text(encoding="utf-8"))

    store = Store(path)
    store.initialize()
    store.initialize()
    assert store.get_job(27)["stage"] == "applied"
    assert store.get_job(27)["deadline"] == "2026-12-14"
    assert store.stage_history(27)[0]["note"] == "Submitted before migration"
    assert store.get_preferences()["roles"] == "Backend, Data"
    assert not store.monitor_settings()["enabled"]
    assert store.outbox() == []

    source = Source("greenhouse", "example", "Example Labs")
    source_id = store.save_source(source)
    store.record_scan(
        source_id,
        Scan([vacancy(source, "27", url="https://job-boards.greenhouse.io/example/jobs/27")]),
    )
    assert [job["id"] for job in store.list_jobs()] == [27]
    assert store.get_job(27)["stage"] == "applied"
    assert store.get_job(27)["listing_state"] == "open"
    assert store.stage_history(27)[0]["note"] == "Submitted before migration"


def test_failed_and_partial_scans_do_not_establish_absence_or_erase_an_application(tmp_path):
    store = Store(tmp_path / "workspace.sqlite")
    store.initialize()
    source = Source("lever", "example", "Example Labs")
    source_id = store.save_source(source)
    found = vacancy(source, "a")
    filler = vacancy(source, "b")
    store.record_scan(source_id, Scan([found]))
    job, = store.list_jobs()
    job_id = job["id"]
    store.set_stage(job_id, "interview", "Interview arranged")

    store.record_scan(source_id, Scan([filler], complete=False, message="Detail feed incomplete"))
    store.record_failure(source_id, "Timed out")
    status = store.get_job(job_id)
    assert status["listing_state"] == "open"
    assert status["stage"] == "interview"
    runs = store.source_runs(source_id)
    assert [run["status"] for run in runs[:3]] == ["failed", "partial", "complete"]
    assert runs[0]["message"] == "Timed out"
    assert runs[1]["message"] == "Detail feed incomplete"
    assert runs[1]["count"] == 1

    store.record_scan(source_id, Scan([filler]))
    assert store.get_job(job_id)["listing_state"] == "possibly_closed"
    store.record_scan(source_id, Scan([filler], complete=False, message="Provider retried"))
    assert store.get_job(job_id)["listing_state"] == "possibly_closed"
    store.record_scan(source_id, Scan([filler]))
    assert store.get_job(job_id)["listing_state"] == "closed"
    assert store.get_job(job_id)["stage"] == "interview"
    assert store.stage_history(job_id)[0]["note"] == "Interview arranged"

    store.record_scan(source_id, Scan([found]))
    assert store.get_job(job_id)["listing_state"] == "open"
    assert store.get_job(job_id)["stage"] == "interview"


def test_cross_post_stays_open_until_no_source_still_reports_it(tmp_path):
    store = Store(tmp_path / "workspace.sqlite")
    store.initialize()
    lever = Source("lever", "example", "Example Labs")
    ashby = Source("ashby", "example", "Example Labs")
    lever_id = store.save_source(lever)
    ashby_id = store.save_source(ashby)
    common = "https://example.com/jobs?jobId=101"
    store.record_scan(lever_id, Scan([vacancy(lever, "lever101", url=common)]))
    store.record_scan(ashby_id, Scan([vacancy(ashby, "ashby101", url=common + "&utm_source=ashby")]))
    post, = store.list_jobs()
    job_id = post["id"]

    for _ in range(2):
        store.record_scan(lever_id, Scan([vacancy(lever, "lever102")]))
    assert store.get_job(job_id)["listing_state"] == "open"

    store.record_scan(ashby_id, Scan([vacancy(ashby, "ashby102")]))
    assert store.get_job(job_id)["listing_state"] == "possibly_closed"
    store.record_scan(ashby_id, Scan([vacancy(ashby, "ashby102")]))
    assert store.get_job(job_id)["listing_state"] == "closed"


def test_empty_board_responses_remain_partial_and_leave_jobs_open(tmp_path):
    store = Store(tmp_path / "workspace.sqlite")
    store.initialize()
    source = Source("greenhouse", "example", "Example Labs")
    source_id = store.save_source(source)
    store.record_scan(source_id, Scan([vacancy(source, "42")]))
    job, = store.list_jobs()

    for _ in range(2):
        store.record_scan(source_id, Scan([]))

    assert store.get_job(job["id"])["listing_state"] == "open"
    assert [run["status"] for run in store.source_runs(source_id)[:2]] == ["partial", "partial"]


def test_explicit_unlisted_sighting_does_not_imply_a_closed_direct_link(tmp_path):
    store = Store(tmp_path / "workspace.sqlite")
    store.initialize()
    source = Source("ashby", "example", "Example Labs")
    source_id = store.save_source(source)
    store.record_scan(source_id, Scan([vacancy(source, "42")]))
    job, = store.list_jobs()

    for _ in range(2):
        store.record_scan(source_id, Scan([vacancy(source, "43")], unlisted_ids=("42",)))

    assert store.get_job(job["id"])["listing_state"] == "open"
