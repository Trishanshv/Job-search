from datetime import date, datetime, timedelta, timezone
from html import escape
import json
import re

from .db import JOB_COLUMNS, timestamp
from .fit import context_key
from .fit_worker import get_fit
from .matching import assess


MAX_CV = 30_000
IST = timezone(timedelta(hours=5, minutes=30), "IST")
DEADLINE_STAGES = {"saved", "preparing"}
STOP_WORDS = set("about from with your have role this that work years experience skills using will their must build worked and the for".split())
SECTION_NAMES = {"education", "experience", "work experience", "projects", "skills", "technical skills",
                 "certifications", "awards", "publications", "languages", "training"}
NON_CLAIMS = re.compile(r"\b(?:no\b|not\b|never\b|without\b|aspirations?|study goals?|goals?|"
                        r"wish(?:list)?|plan(?:ned|s)?|learning targets?|future|to learn)\b", re.I)


def get_cv(store):
    with store._connect() as db:
        row = db.execute("SELECT * FROM cv_revisions ORDER BY id DESC LIMIT 1").fetchone()
        return dict(row) if row else None


def save_cv(store, original):
    if not original.strip() or len(original) > MAX_CV or "\x00" in original:
        raise ValueError(f"Enter verified CV text up to {MAX_CV:,} characters.")
    with store._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute("SELECT id, original FROM cv_revisions ORDER BY id DESC LIMIT 1").fetchone()
        if previous and previous["original"] == original:
            return previous["id"]
        return db.execute("INSERT INTO cv_revisions(original, created_at) VALUES (?, ?) RETURNING id",
                          (original, timestamp())).fetchone()[0]


def _tokens(text):
    return set(re.findall(r"\b\w[\w+#.-]*", text.casefold())) - STOP_WORDS


def _select(original, job, skills):
    keywords = _tokens(job["title"] + " " + job["description"][:12_000])
    important = set().union(*(_tokens(skill["value"]) for skill in skills))
    rows = [(i, line) for i, line in enumerate(original.splitlines()) if line.strip()]
    candidates = []
    heading = None
    for index, line in rows:
        label = line.strip().strip("# ").rstrip(":").casefold()
        if line.rstrip().endswith(":") or label in SECTION_NAMES or (
                line.lstrip().startswith("#") and index != rows[0][0]):
            heading = (index, label)
            continue
        if heading and NON_CLAIMS.search(heading[1]):
            continue
        words = _tokens(line)
        candidates.append((index, 3 * len(words & important) + len(words & keywords),
                           heading[0] if heading else None))
    ranked = sorted((row for row in candidates if row[1] > 0), key=lambda row: (-row[1], row[0]))[:8]
    indices = {i for index, _, context in ranked for i in (index, context) if i is not None}
    if rows:
        indices.add(rows[0][0])
        indices.update(i for i, line in rows[:4] if re.search(r"@|linkedin\.com|github\.com|\+\d", line, re.I))
    return list(dict.fromkeys(line for i, line in rows if i in indices))


def _package(original, job, preferences, analysis):
    report = (analysis or {}).get("report") or {}
    selected = _select(original, job, report.get("skills", []))
    fit = [assess(job, preferences).reason]
    for overlap in report.get("matches", []):
        fit.append(f"{overlap['requirement']}: posting says “{overlap['job_evidence']}” "
                   f"and your fit profile says “{overlap['profile_evidence']}”.")
    fit.extend(f"Check requirement: {claim['value']}" for claim in report.get("gaps", [])[:3])
    answers = [
        f"Why this role? I’m interested in the {job['title']} opening at {job['company']} and would like "
        "to discuss how the experience in my CV relates to the work.",
        "What relevant experience would you bring? Choose a fact from the tailored CV and describe "
        "your own contribution and the outcome.",
        "What is your availability and eligibility? Add your actual dates and confirm the employer’s requirements.",
    ]
    recruiter = (
        f"Hello {job['company']} recruiting team,\n\nI’m interested in the {job['title']} opening. "
        "I’d welcome the chance to discuss my background and what success looks like in this role.\n\nThank you."
    )
    interview = [f"What would you prioritize in your first weeks as a {job['title']}?",
                 "Which project best demonstrates your contribution? Explain your decisions and the outcome."]
    interview.extend(f"How would you demonstrate your experience with {claim['value']}?"
                     for claim in report.get("skills", [])[:2])
    if not report:
        interview.append(f"What would you ask the {job['company']} team to clarify about this posting?")
    return {"title": job["title"], "company": job["company"], "url": job["url"], "selected": selected,
            "fit": fit, "answers": answers, "recruiter": recruiter, "interview": interview}


def create_draft(store, job_id):
    analysis = get_fit(store, job_id)
    with store._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        job = db.execute(f"SELECT {JOB_COLUMNS} FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if job is None:
            raise LookupError("Job not found.")
        cv = db.execute("SELECT * FROM cv_revisions ORDER BY id DESC LIMIT 1").fetchone()
        if cv is None:
            raise ValueError("Save your verified CV before creating an application draft.")
        profile = db.execute("SELECT facts, model FROM fit_profile WHERE id = 1").fetchone()
        if analysis and analysis.get("input_key") != context_key(dict(job), profile):
            analysis = None
        preferences = db.execute("SELECT * FROM preferences WHERE id = 1").fetchone()
        snapshot = json.dumps(_package(cv["original"], dict(job), dict(preferences), analysis), ensure_ascii=False)
        previous = db.execute("""SELECT id, cv_revision, snapshot FROM application_drafts
                                 WHERE job_id = ? ORDER BY id DESC LIMIT 1""", (job_id,)).fetchone()
        if previous and previous["cv_revision"] == cv["id"] and previous["snapshot"] == snapshot:
            return previous["id"]
        return db.execute("""INSERT INTO application_drafts(job_id, cv_revision, snapshot, created_at)
                             VALUES (?, ?, ?, ?) RETURNING id""",
                          (job_id, cv["id"], snapshot, timestamp())).fetchone()[0]


def _read_draft(db, job_id, draft_id=None):
    row = db.execute("""
        SELECT d.*, cv.original FROM application_drafts d JOIN cv_revisions cv ON cv.id = d.cv_revision
        WHERE d.job_id = ? AND (? IS NULL OR d.id = ?) ORDER BY d.id DESC LIMIT 1
    """, (job_id, draft_id, draft_id)).fetchone()
    if row is None:
        return None
    result = dict(row)
    contents = json.loads(result.pop("snapshot"))
    return {**result, **contents}


def get_draft(store, job_id, draft_id=None):
    with store._connect() as db:
        return _read_draft(db, job_id, draft_id)


def list_drafts(store, job_id):
    with store._connect() as db:
        return [dict(row) for row in db.execute(
            """SELECT id, cv_revision, created_at, reviewed_at FROM application_drafts
               WHERE job_id = ? ORDER BY id DESC""", (job_id,))]


def review_draft(store, job_id, draft_id):
    with store._connect() as db:
        if not db.execute("""UPDATE application_drafts SET reviewed_at = coalesce(reviewed_at, ?)
                             WHERE id = ? AND job_id = ?""", (timestamp(), draft_id, job_id)).rowcount:
            raise LookupError("Application draft not found.")


def _markdown(value):
    return re.sub(r"([\\`*_\[\]#|])", r"\\\1", escape(value, quote=False))


def export_draft(store, job_id, draft_id, cv_only=False):
    with store._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        draft = _read_draft(db, job_id, draft_id)
        if not draft:
            raise LookupError("Application draft not found.")
        if not draft["reviewed_at"]:
            raise ValueError("Review the application draft before exporting.")
        db.execute("INSERT INTO application_exports(draft_id, exported_at) VALUES (?, ?)", (draft_id, timestamp()))
        if cv_only:
            return "\n".join(draft["selected"]) + "\n"
        content = [f"# {_markdown(draft['title'])} · {_markdown(draft['company'])}",
                   f"CV revision {draft['cv_revision']} · Draft {draft_id}", "## Tailored CV"]
        content.extend(f"- {_markdown(line)}" for line in draft["selected"])
        for field, label in (("fit", "Fit brief"), ("answers", "Application answer drafts"),
                             ("interview", "Interview questions")):
            content.append(f"## {label}")
            content.extend(f"- {_markdown(line)}" for line in draft[field])
        content.extend(["## Recruiter draft", _markdown(draft["recruiter"])])
        return "\n\n".join(content) + "\n"


def add_followup(store, job_id, due, note):
    try:
        due = date.fromisoformat(due).isoformat()
    except (TypeError, ValueError) as error:
        raise ValueError("Enter a valid follow-up date.") from error
    note = note.strip()
    if not note or len(note) > 800:
        raise ValueError("Enter a follow-up note up to 800 characters.")
    with store._connect() as db:
        if not db.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone():
            raise LookupError("Job not found.")
        return db.execute("""INSERT INTO application_followups(job_id, due, note, created_at)
                             VALUES (?, ?, ?, ?) RETURNING id""", (job_id, due, note, timestamp())).fetchone()[0]


def complete_followup(store, job_id, followup_id):
    with store._connect() as db:
        if not db.execute("""UPDATE application_followups SET completed_at = coalesce(completed_at, ?)
                             WHERE job_id = ? AND id = ?""", (timestamp(), job_id, followup_id)).rowcount:
            raise LookupError("Follow-up not found.")


def list_followups(store, job_id):
    with store._connect() as db:
        return [dict(row) for row in db.execute("""SELECT * FROM application_followups WHERE job_id = ?
                                                 ORDER BY completed_at IS NOT NULL, due, id""", (job_id,))]


def _local_due(value):
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError):
        try:
            actual = datetime.fromisoformat(value)
            return (actual.astimezone(IST) if actual.tzinfo else actual).date().isoformat()
        except (TypeError, ValueError):
            return None


def upcoming(store):
    with store._connect() as db:
        rows = [dict(row) for row in db.execute("""
            SELECT 'followup' AS kind, f.id, f.job_id, f.due, f.note, j.title, j.company
            FROM application_followups f JOIN jobs j ON j.id = f.job_id
            WHERE f.completed_at IS NULL
        """)]
        jobs = db.execute("""SELECT id, title, company, deadline, stage FROM jobs
                             WHERE archived = 0 AND deadline <> '' AND stage <> 'new'""")
        for job in jobs:
            if job["stage"] in DEADLINE_STAGES and (due := _local_due(job["deadline"])):
                rows.append({"kind": "deadline", "id": None, "job_id": job["id"], "due": due,
                             "note": "Application deadline", "title": job["title"], "company": job["company"]})
    return sorted(rows, key=lambda row: (row["due"], row["kind"], row["job_id"], row["id"] or 0))
