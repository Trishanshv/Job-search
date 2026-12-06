from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from job_search.db import Store
from job_search.models import Posting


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
