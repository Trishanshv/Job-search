from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sqlite3
from threading import Thread
from urllib.parse import urlsplit
from urllib.request import urlopen

import pytest

from job_search.applications import get_draft, list_followups
from job_search.db import Store
from job_search.discovery import Scan, Source
from job_search.models import Posting
from job_search.web import create_server


def make_posting():
    return Posting(
        title="Software Engineering Intern",
        company="Example",
        url="https://example.com/careers?jobId=101",
        location="Pune, India",
        description="Build internal tooling in Python.",
        posted_at="2026-12-01",
        deadline="2026-12-14",
    )


def test_application_history_survives_restarts_and_repeated_posting_import(tmp_path):
    path = tmp_path / "workspace.sqlite"
    store = Store(path)
    store.initialize()
    posting = make_posting()
    job_id = store.save_posting(posting)

    store.set_stage(job_id, "saved", "Worth a closer look")
    store.set_stage(job_id, "applied", "Submitted via employer portal")
    store.set_stage(job_id, "interview", "Interview booked")

    restarted = Store(path)
    restarted.initialize()
    duplicate = replace(posting, url=posting.url + "&utm_source=feed")
    assert restarted.save_posting(duplicate) == job_id
    assert restarted.save_posting(duplicate) == job_id
    assert [job["id"] for job in restarted.list_jobs()] == [job_id]

    job = restarted.get_job(job_id)
    assert job["stage"] == "interview"
    assert job["posted_at"] == "2026-12-01"
    assert job["deadline"] == "2026-12-14"
    history = restarted.stage_history(job_id)
    assert [(event["stage"], event["note"]) for event in history] == [
        ("saved", "Worth a closer look"),
        ("applied", "Submitted via employer portal"),
        ("interview", "Interview booked"),
    ]


def test_repeating_stage_does_not_duplicate_history_without_a_note(tmp_path):
    store = Store(tmp_path / "workspace.sqlite")
    store.initialize()
    job_id = store.save_posting(make_posting())

    store.set_stage(job_id, "applied", "Sent")
    store.set_stage(job_id, "applied")
    store.set_stage(job_id, "applied", "Confirmation received")

    assert [event["note"] for event in store.stage_history(job_id)] == [
        "Sent",
        "Confirmation received",
    ]


def test_invalid_import_batch_does_not_leave_partial_records(tmp_path):
    store = Store(tmp_path / "workspace.sqlite")
    store.initialize()
    posting = make_posting()
    invalid = replace(posting, title="")

    with pytest.raises(ValueError):
        store.save_postings([posting, invalid])

    assert store.list_jobs() == []
    assert len(store.save_postings([posting])) == 1


def test_provider_id_survives_changed_posting_url(tmp_path):
    store = Store(tmp_path / "workspace.sqlite")
    store.initialize()
    posting = replace(
        make_posting(),
        source="greenhouse:example",
        external_id="431",
        url="https://example.com/open-roles/software-intern",
    )
    job_id = store.save_posting(posting)
    store.set_stage(job_id, "applied", "Submitted through employer")
    moved = replace(posting, url="https://example.com/careers/internship/431")

    assert store.save_posting(moved) == job_id
    assert store.get_job(job_id)["stage"] == "applied"
    assert store.stage_history(job_id)[0]["note"] == "Submitted through employer"


def test_replaying_the_old_url_after_provider_redirect_preserves_original_job(tmp_path):
    store = Store(tmp_path / "workspace.sqlite")
    store.initialize()
    original_link = make_posting()
    posting = replace(original_link, source="greenhouse:example", external_id="101")
    job_id = store.save_posting(posting)
    store.set_stage(job_id, "interview", "Interview booked")
    moved = replace(posting, url="https://example.com/openings/101")
    assert store.save_posting(moved) == job_id

    assert store.save_posting(original_link) == job_id
    assert len(store.list_jobs()) == 1
    assert store.get_job(job_id)["stage"] == "interview"
    assert store.stage_history(job_id)[0]["note"] == "Interview booked"


def test_description_only_intake_has_stable_identity(tmp_path):
    store = Store(tmp_path / "workspace.sqlite")
    store.initialize()
    posting = replace(make_posting(), url="")

    job_id = store.save_posting(posting)
    assert store.save_posting(posting) == job_id
    assert store.get_job(job_id)["description"] == "Build internal tooling in Python."

    separate = replace(posting, description="Create machine learning prototypes.")
    assert store.save_posting(separate) != job_id


def test_repeat_import_updates_last_seen_without_rewriting_original_dates(tmp_path, monkeypatch):
    store = Store(tmp_path / "workspace.sqlite")
    store.initialize()
    seen_first = "2026-12-02T08:30:00+00:00"
    seen_again = "2026-12-03T09:45:00+00:00"
    monkeypatch.setattr("job_search.db.timestamp", lambda: seen_first)
    posting = make_posting()
    job_id = store.save_posting(posting)
    monkeypatch.setattr("job_search.db.timestamp", lambda: seen_again)
    assert store.save_posting(replace(posting, posted_at="", deadline="")) == job_id

    updated = store.get_job(job_id)
    assert updated["first_seen"] == seen_first
    assert updated["last_seen"] == seen_again
    assert updated["posted_at"] == posting.posted_at
    assert updated["deadline"] == posting.deadline


def test_overlapping_reimports_return_the_same_job(tmp_path):
    store = Store(tmp_path / "workspace.sqlite")
    store.initialize()
    posting = make_posting()
    from_alert = replace(posting, url=posting.url + "&utm_source=alert")

    with ThreadPoolExecutor(max_workers=2) as users:
        job_ids = list(users.map(store.save_posting, (posting, from_alert)))

    assert job_ids[0] == job_ids[1]
    assert [job["id"] for job in store.list_jobs()] == job_ids[:1]


def test_distinct_posting_ids_remain_distinct_and_archive_is_reversible(tmp_path):
    store = Store(tmp_path / "workspace.sqlite")
    store.initialize()
    first = make_posting()
    first_id = store.save_posting(first)
    second_id = store.save_posting(replace(first, url=first.url.replace("101", "102")))
    assert first_id != second_id

    store.set_stage(first_id, "saved", "Remember this role")
    store.set_archived(first_id, True)
    assert [row["id"] for row in store.list_jobs()] == [second_id]
    assert {row["id"] for row in store.list_jobs(include_archived=True)} == {first_id, second_id}

    store.set_archived(first_id, False)
    assert {row["id"] for row in store.list_jobs()} == {first_id, second_id}
    assert store.get_job(first_id)["stage"] == "saved"
    assert any(row["note"] == "Remember this role" for row in store.stage_history(first_id))


def test_online_backup_and_restore_preserve_application_notes(tmp_path):
    live_path = tmp_path / "live.sqlite"
    backup_path = tmp_path / "backup.sqlite"
    restored_path = tmp_path / "restored.sqlite"
    store = Store(live_path)
    store.initialize()
    job_id = store.save_posting(make_posting())
    store.set_stage(job_id, "applied", "Submitted")
    store.backup(backup_path)
    store.set_stage(job_id, "interview", "Added after backup")

    Store.restore_to(backup_path, restored_path)
    restored = Store(restored_path)
    restored.initialize()

    assert store.get_job(job_id)["stage"] == "interview"
    assert restored.get_job(job_id)["stage"] == "applied"
    assert [event["note"] for event in restored.stage_history(job_id) if event["note"]] == ["Submitted"]


def test_backup_and_restore_do_not_overwrite_existing_destination(tmp_path):
    store = Store(tmp_path / "workspace.sqlite")
    store.initialize()
    backup_path = tmp_path / "backup.sqlite"
    store.backup(backup_path)
    existing = tmp_path / "exists.sqlite"
    original = b"an existing destination"
    existing.write_bytes(original)

    with pytest.raises((FileExistsError, ValueError)):
        store.backup(existing)
    assert existing.read_bytes() == original

    with pytest.raises((FileExistsError, ValueError)):
        Store.restore_to(backup_path, existing)
    assert existing.read_bytes() == original


def test_preferences_survive_store_restart(tmp_path):
    path = tmp_path / "workspace.sqlite"
    store = Store(path)
    store.initialize()
    store.save_preferences("Firmware, Backend", "Pune, Remote India", 2)
    restarted = Store(path)
    restarted.initialize()

    preferences = restarted.get_preferences()
    assert preferences["roles"] == "Firmware, Backend"
    assert preferences["locations"] == "Pune, Remote India"
    assert preferences["max_years"] == 2



LEVER_POST = "https://jobs.lever.co/example-split/decece5a-e474-46a8-a2f7-d886458b9c3e"


def test_manual_lever_apply_url_and_provider_scan_share_job_and_history(tmp_path):
    store = Store(tmp_path / "workspace.sqlite3")
    store.initialize()
    source = Source("lever", "example-split", "Example")
    source_id = store.save_source(source)
    application = replace(make_posting(), url=LEVER_POST + "/apply")
    job_id = store.save_posting(application)
    store.set_stage(job_id, "applied", "Submitted before provider sync")
    external_id = LEVER_POST.rsplit("/", 1)[1]
    official = replace(application, url=LEVER_POST, source=source.key, external_id=external_id)
    store.record_scan(source_id, Scan([official]))

    posting, = store.list_jobs()
    assert posting["id"] == job_id
    assert posting["stage"] == "applied"
    assert store.stage_history(job_id)[0]["note"] == "Submitted before provider sync"
    assert store.save_posting(application) == job_id


def seed_legacy_lever_split(path):
    fixture = Path(__file__).parent / "fixtures" / "workspace_v6_lever_split.sql"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(fixture.read_text(encoding="utf-8"))


def test_schema_upgrade_merges_legacy_lever_split_and_preserves_related_records(tmp_path):
    path = tmp_path / "legacy-workspace.sqlite3"
    seed_legacy_lever_split(path)

    original_snapshot = path.read_bytes()
    restored_path = tmp_path / "restored-workspace.sqlite3"
    Store.restore_to(path, restored_path)
    store = Store(restored_path)
    store.initialize()
    store.initialize()
    assert path.read_bytes() == original_snapshot
    matches = [job for job in store.list_jobs(include_archived=True) if LEVER_POST in job["url"]]
    job, = matches
    assert job["stage"] == "interview"
    assert [(event["stage"], event["note"]) for event in store.stage_history(job["id"])] == [
        ("applied", "Application submitted on the original manual record"),
        ("interview", "Interview booked on the provider record"),
    ]
    assert {followup["note"] for followup in list_followups(store, job["id"])} == {
        "Follow-up from the manual record", "Follow-up from the provider record",
    }
    draft = get_draft(store, job["id"])
    assert draft["reviewed_at"]
    assert "Built Python APIs for a classroom project." in draft["original"]
    alert, = store.outbox()
    assert alert["job_id"] == job["id"]
    assert alert["status"] == "sent"
    assert alert["message_id"] == "synthetic-v6-accepted"
    with closing(sqlite3.connect(restored_path)) as db:
        assert db.execute("SELECT count(*) FROM application_exports WHERE draft_id = ?",
                          (draft["id"],)).fetchone()[0] == 1
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_merged_legacy_job_route_stays_valid_and_id_cannot_be_reused(tmp_path):
    path = tmp_path / "legacy-workspace.sqlite3"
    seed_legacy_lever_split(path)
    with closing(sqlite3.connect(path)) as db:
        original_ids = {row[0] for row in db.execute(
            "SELECT id FROM jobs WHERE url IN (?, ?)", (LEVER_POST, LEVER_POST + "/apply")
        )}
    assert len(original_ids) == 2

    store = Store(path)
    store.initialize()
    merged, = [job for job in store.list_jobs() if LEVER_POST in job["url"]]
    old_id, = original_ids - {merged["id"]}
    fresh_id = store.save_posting(replace(make_posting(), url="https://example.org/jobs/new"))
    assert fresh_id not in original_ids

    with create_server(store) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with urlopen(f"http://127.0.0.1:{server.server_port}/jobs/{old_id}", timeout=3) as response:
                rendered = response.read().decode("utf-8")
                assert response.status == 200
                assert (
                    urlsplit(response.geturl()).path == f"/jobs/{merged['id']}"
                    or f'action="/jobs/{merged["id"]}/stage"' in rendered
                )
                assert "Interview booked on the provider record" in rendered
        finally:
            server.shutdown()
            worker.join(timeout=3)


def test_migration_retains_sent_alert_and_preserves_merged_pending_history(tmp_path):
    path = tmp_path / "legacy-workspace.sqlite3"
    seed_legacy_lever_split(path)
    with closing(sqlite3.connect(path)) as db, db:
        old_id = db.execute("SELECT id FROM jobs WHERE url = ?", (LEVER_POST + "/apply",)).fetchone()[0]
        db.execute(
            """INSERT INTO alert_outbox(job_id, status, created_at, next_at, attempts, last_error)
               VALUES (?, 'pending', '2026-12-11T08:00:00+00:00', '2026-12-11T08:03:00+00:00', 1, ?)""",
            (old_id, "Pending fixture retry before migration"),
        )

    store = Store(path)
    store.initialize()
    alert, = store.outbox()
    assert alert["status"] == "sent"
    assert alert["message_id"] == "synthetic-v6-accepted"
    with closing(sqlite3.connect(path)) as db:
        preserved = db.execute("SELECT * FROM merged_alerts").fetchall()
        assert "Pending fixture retry before migration" in str(preserved)
        assert "pending" in str(preserved)
