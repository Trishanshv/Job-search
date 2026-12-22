from datetime import date, timedelta
import json

import pytest

from job_search.applications import (
    add_followup,
    complete_followup,
    create_draft,
    export_draft,
    get_cv,
    get_draft,
    review_draft,
    save_cv,
    upcoming,
    validate_draft_cv,
)
from job_search.db import Store
from job_search.discovery import Scan, Source
from job_search.models import Posting


ORIGINAL = (
    "Example Applicant\n"
    "Built Python APIs for a student project.\n"
    "Wrote unit tests for Python tooling.\n"
    "Organized a photography club outing."
)


@pytest.fixture
def application_workspace(tmp_path):
    store = Store(tmp_path / "workspace.sqlite3")
    store.initialize()
    job_id = store.save_posting(Posting(
        title="Python Software Engineer Intern",
        company="Example Labs",
        url="https://example.com/careers?jobId=15",
        location="Pune, India",
        description="Build Python APIs. Experience operating production Kubernetes is desirable.",
        job_type="internship",
        deadline=(date.today() + timedelta(days=5)).isoformat(),
    ))
    return store, job_id


def test_draft_keeps_original_snapshot_and_selects_only_exact_cv_lines(application_workspace):
    store, job_id = application_workspace
    assert get_cv(store) is None
    cv_id = save_cv(store, ORIGINAL)
    draft_id = create_draft(store, job_id)
    draft = get_draft(store, job_id, draft_id)

    assert draft["id"] == draft_id
    assert draft["job_id"] == job_id
    assert draft["cv_revision"] == cv_id
    assert draft["original"] == ORIGINAL
    assert "Built Python APIs for a student project." in draft["selected"]
    assert all(line in ORIGINAL.splitlines() for line in draft["selected"])
    assert "production Kubernetes" not in "\n".join(draft["selected"])
    assert draft["fit"] and draft["answers"] and draft["recruiter"] and draft["interview"]
    assert not draft["reviewed_at"]
    assert get_cv(store)["original"] == ORIGINAL
    assert store.get_job(job_id)["stage"] == "new"


def test_draft_excludes_negative_cv_section_and_retains_affirmative_heading(application_workspace):
    store, job_id = application_workspace
    cv = "Applicant\nNo professional experience with:\nKubernetes in production\nProjects:\nBuilt a Python API"
    save_cv(store, cv)
    draft = get_draft(store, job_id, create_draft(store, job_id))

    assert "Kubernetes in production" not in draft["selected"]
    assert "Projects:" in draft["selected"]
    assert "Built a Python API" in draft["selected"]
    assert draft["original"] == cv


def test_review_required_and_export_reopens_old_cv_revision_after_profile_changes(application_workspace):
    store, job_id = application_workspace
    first_cv = save_cv(store, ORIGINAL)
    first_draft = create_draft(store, job_id)
    with pytest.raises(ValueError):
        export_draft(store, job_id, first_draft)

    review_draft(store, job_id, first_draft)
    exported = export_draft(store, job_id, first_draft)
    assert "Built Python APIs for a student project." in exported
    assert get_draft(store, job_id, first_draft)["reviewed_at"]

    current = "Example Applicant\nAutomated a different Python classroom exercise."
    second_cv = save_cv(store, current)
    assert second_cv != first_cv
    second_draft = create_draft(store, job_id)
    assert second_draft != first_draft
    assert get_draft(store, job_id, second_draft)["cv_revision"] == second_cv
    assert get_draft(store, job_id, second_draft)["original"] == current
    assert not get_draft(store, job_id, second_draft)["reviewed_at"]

    stored = store.get_job(job_id)
    refreshed = Posting(
        title="Reposted Backend Internship", company=stored["company"], url=stored["url"],
        location=stored["location"], description=stored["description"],
    )
    assert store.save_posting(refreshed) == job_id

    reopened = Store(store.path)
    reopened.initialize()
    assert get_cv(reopened)["original"] == current
    assert get_draft(reopened, job_id, first_draft)["original"] == ORIGINAL
    assert export_draft(reopened, job_id, first_draft) == exported
    assert "different Python classroom" not in exported
    with pytest.raises(ValueError):
        export_draft(reopened, job_id, second_draft)


def test_review_and_export_cannot_cross_job_boundaries(application_workspace):
    store, job_id = application_workspace
    save_cv(store, ORIGINAL)
    draft_id = create_draft(store, job_id)
    other_id = store.save_posting(Posting(
        "Backend Intern", "Another Company", "https://example.com/careers?jobId=16",
        location="Pune, India",
    ))

    assert get_draft(store, other_id, draft_id) is None
    with pytest.raises(LookupError):
        review_draft(store, other_id, draft_id)
    with pytest.raises(LookupError):
        export_draft(store, other_id, draft_id)
    assert not get_draft(store, job_id, draft_id)["reviewed_at"]


def test_followup_and_deadline_persist_without_changing_application_history(application_workspace):
    store, job_id = application_workspace
    store.set_stage(job_id, "saved", "Added to shortlist")
    store.set_stage(job_id, "applied", "Submitted on company site")
    due = (date.today() + timedelta(days=2)).isoformat()
    note = "Follow up about the application"
    followup_id = add_followup(store, job_id, due, note)
    actionable_deadline = (date.today() + timedelta(days=3)).isoformat()
    other_id = store.save_posting(Posting(
        "Backend Intern", "Another Company", "https://example.com/careers?jobId=16",
        location="Pune, India", deadline=actionable_deadline,
    ))
    store.set_stage(other_id, "saved")
    with pytest.raises(LookupError):
        complete_followup(store, other_id, followup_id)

    reopened = Store(store.path)
    reopened.initialize()
    actions = upcoming(reopened)
    assert [(action["kind"], action["due"], action["job_id"]) for action in actions] == [
        ("followup", due, job_id),
        ("deadline", actionable_deadline, other_id),
    ]
    assert next(action for action in actions if action["kind"] == "followup")["note"] == note

    complete_followup(reopened, job_id, followup_id)
    assert not any(action["job_id"] == job_id and action["due"] == due for action in upcoming(reopened))
    assert any(action["job_id"] == other_id and action["due"] == actionable_deadline for action in upcoming(reopened))
    assert reopened.get_job(job_id)["stage"] == "applied"
    assert [event["note"] for event in reopened.stage_history(job_id)] == [
        "Added to shortlist", "Submitted on company site",
    ]


def test_upcoming_keeps_overdue_open_followups_in_chronological_order(application_workspace):
    store, job_id = application_workspace
    store.set_stage(job_id, "saved")
    later = (date.today() + timedelta(days=1)).isoformat()
    overdue = (date.today() - timedelta(days=2)).isoformat()
    add_followup(store, job_id, later, "Follow up tomorrow")
    add_followup(store, job_id, overdue, "Overdue action")

    actions = upcoming(store)
    assert [action["due"] for action in actions] == [overdue, later, store.get_job(job_id)["deadline"]]
    assert actions[0]["kind"] == "followup"
    assert actions[0]["note"] == "Overdue action"


def test_unpunctuated_cv_heading_never_separates_skill_from_qualifier(application_workspace):
    store, job_id = application_workspace
    cv = (
        "Applicant\nNo professional experience with\nKubernetes in production\n"
        "Learning goals\nProduction Kubernetes deployment\nProjects:\nBuilt a Python API"
    )
    save_cv(store, cv)
    draft = get_draft(store, job_id, create_draft(store, job_id))
    assert draft["original"] == cv
    assert "Built a Python API" in draft["selected"]
    for skill, qualifier in (
        ("Kubernetes in production", "No professional experience with"),
        ("Production Kubernetes deployment", "Learning goals"),
    ):
        if skill in draft["selected"]:
            assert draft["selected"][draft["selected"].index(skill) - 1] == qualifier
    review_draft(store, job_id, draft["id"])
    export = export_draft(store, job_id, draft["id"], cv_only=True)
    assert "Built a Python API" in export
    assert get_cv(store)["original"] == cv


def test_repeated_bullets_need_each_employer_in_source_order():
    first, second = "Coastal Widgets - Analyst", "Mountain Labs - Platform Engineer"
    bullet = "- Built Python services."
    selection = ["Applicant", "Experience:", first, bullet, second, bullet]
    draft = {"original": "\n".join(selection), "selected": selection}
    validate_draft_cv(draft)
    draft["selected"] = [line for line in selection if line != second]
    with pytest.raises(ValueError, match="original CV context"):
        validate_draft_cv(draft)


def test_wrapped_cv_negation_is_preserved_or_omitted(application_workspace):
    store, job_id = application_workspace
    cv = "Applicant\nExperience:\nI have not used\nKubernetes in production.\nProjects:\nBuilt a Python API"
    save_cv(store, cv)
    draft = get_draft(store, job_id, create_draft(store, job_id))
    assert "Built a Python API" in draft["selected"]
    if "Kubernetes in production." in draft["selected"]:
        assert draft["selected"][draft["selected"].index("Kubernetes in production.") - 1] == "I have not used"


def test_confirmed_closure_hides_deadline_but_retains_followup_and_can_reopen(tmp_path):
    store = Store(tmp_path / "workspace.sqlite3")
    store.initialize()
    source = Source("greenhouse", "fixture-deadlines", "Example Labs")
    source_id = store.save_source(source)
    due = (date.today() + timedelta(days=5)).isoformat()
    job = Posting("Backend Software Engineer Intern", source.company,
                  "https://example.com/careers?jobId=15", location="Pune, India",
                  source=source.key, external_id="15", deadline=due, job_type="internship")
    other = Posting("Backend Engineer", source.company,
                    "https://example.com/careers?jobId=16", location="Pune, India",
                    source=source.key, external_id="16")
    store.record_scan(source_id, Scan([job, other]))
    job_id = next(row["id"] for row in store.list_jobs() if row["external_id"] == "15")
    store.set_stage(job_id, "saved", "Shortlisted from board")
    add_followup(store, job_id, due, "Personal follow-up")
    assert {row["kind"] for row in upcoming(store) if row["job_id"] == job_id} == {"deadline", "followup"}

    store.record_scan(source_id, Scan([other]))
    assert store.get_job(job_id)["listing_state"] == "possibly_closed"
    assert "deadline" in {row["kind"] for row in upcoming(store) if row["job_id"] == job_id}
    store.record_scan(source_id, Scan([other]))
    assert store.get_job(job_id)["listing_state"] == "closed"
    assert {row["kind"] for row in upcoming(store) if row["job_id"] == job_id} == {"followup"}
    assert store.stage_history(job_id)[0]["note"] == "Shortlisted from board"

    store.record_scan(source_id, Scan([job, other]))
    assert store.get_job(job_id)["listing_state"] == "open"
    assert {row["kind"] for row in upcoming(store) if row["job_id"] == job_id} == {"deadline", "followup"}


def test_previously_reviewed_unsafe_draft_cannot_export_without_regeneration(application_workspace):
    store, job_id = application_workspace
    cv = "Applicant\nNo professional experience with\nKubernetes in production\nProjects:\nBuilt a Python API"
    save_cv(store, cv)
    prior_draft = create_draft(store, job_id)
    review_draft(store, job_id, prior_draft)
    with store._connect() as db:
        snapshot = json.loads(db.execute(
            "SELECT snapshot FROM application_drafts WHERE id = ?", (prior_draft,)
        ).fetchone()[0])
        snapshot["selected"] = ["Applicant", "Kubernetes in production"]
        db.execute("UPDATE application_drafts SET snapshot = ? WHERE id = ?",
                   (json.dumps(snapshot), prior_draft))

    assert get_draft(store, job_id, prior_draft)["reviewed_at"]
    with pytest.raises(ValueError):
        export_draft(store, job_id, prior_draft)
    current = create_draft(store, job_id)
    assert current != prior_draft
    with pytest.raises(ValueError):
        export_draft(store, job_id, current)
    review_draft(store, job_id, current)
    exported = export_draft(store, job_id, current, cv_only=True)
    assert "Kubernetes in production" not in exported
    assert "Built a Python API" in exported
    assert get_cv(store)["original"] == cv


def test_selected_work_bullet_keeps_unpunctuated_employer_attribution(application_workspace):
    store, job_id = application_workspace
    employer = "Coastal Widgets — Quality Analyst"
    claim = "- Built Python APIs for a QA report."
    cv = f"Applicant\nExperience:\n{employer}\n{claim}\nProjects:\nBuilt a Python API for coursework."
    save_cv(store, cv)
    draft = get_draft(store, job_id, create_draft(store, job_id))
    assert draft["original"] == cv
    if claim in draft["selected"]:
        assert draft["selected"][draft["selected"].index(claim) - 1] == employer


def test_adjacent_roles_keep_relevant_bullet_with_its_actual_employer(application_workspace):
    store, job_id = application_workspace
    employer = "Mountain Labs - Platform Engineer"
    claim = "- Built Kubernetes tooling."
    cv = (
        "Applicant\nExperience:\nCoastal Widgets - Quality Analyst\n- Catalogued fixtures.\n"
        f"{employer}\n{claim}"
    )
    save_cv(store, cv)
    draft = get_draft(store, job_id, create_draft(store, job_id))

    selected = draft["selected"]
    assert claim in selected
    assert selected[selected.index(claim) - 1] == employer
    assert draft["original"] == cv


def test_legacy_review_cannot_export_a_claim_missing_its_wrapped_qualifier(application_workspace):
    store, job_id = application_workspace
    claim = "- Built Python APIs."
    qualifier = "  Classroom use only."
    cv = f"Applicant\nProjects:\n{claim}\n{qualifier}"
    save_cv(store, cv)
    prior_id = create_draft(store, job_id)
    review_draft(store, job_id, prior_id)
    with store._connect() as db:
        snapshot = json.loads(db.execute(
            "SELECT snapshot FROM application_drafts WHERE id = ?", (prior_id,)
        ).fetchone()[0])
        snapshot["selected"] = ["Applicant", "Projects:", claim]
        db.execute("UPDATE application_drafts SET snapshot = ? WHERE id = ?",
                   (json.dumps(snapshot), prior_id))

    with pytest.raises(ValueError):
        export_draft(store, job_id, prior_id, cv_only=True)
    current_id = create_draft(store, job_id)
    assert current_id != prior_id
    review_draft(store, job_id, current_id)
    assert f"{claim}\n{qualifier}" in export_draft(store, job_id, current_id, cv_only=True)
    assert get_cv(store)["original"] == cv
