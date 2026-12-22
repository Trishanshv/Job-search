from datetime import date, datetime
from html import escape
import json
import re

from .db import JOB_COLUMNS, timestamp
from .deadlines import IST, deadline_passed, local_deadline
from .fit import context_key
from .fit_worker import get_fit
from .matching import assess


MAX_CV = 30_000
STOP_WORDS = set("about from with your have role this that work years experience skills using will their must build worked and the for".split())
SECTION_NAMES = {"education", "experience", "work experience", "projects", "skills", "technical skills",
                 "certifications", "awards", "publications", "languages", "training"}
NON_CLAIMS = re.compile(r"\b(?:no\b|not\b|never\b|without\b|aspirations?|study goals?|goals?|"
                        r"wish(?:list)?|plan(?:ned|s)?|learning targets?|future|to learn)\b", re.I)
NON_CLAIM_HEADING = re.compile(
    r"^(?:no\b|not\b|never\b|without\b|aspirations?\b|(?:(?:study|learning)\s+)?goals?\b|"
    r"wish(?:list)?\b|learning targets?\b|future\b|to learn\b)", re.I
)
NON_CLAIM_TEXT = re.compile(r"\b(?:no|not|never|without|unfamiliar|(?:plan|plans|planned) to|to learn)\b", re.I)
BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
CONTACT = re.compile(r"@|linkedin\.com|github\.com|\+\d", re.I)
ROLE_ATTRIBUTION = re.compile(r"\S.*\s[-–—|]\s+\S.*|[A-Z][\w.'’-]*(?:\s+[A-Z][\w.'’-]*){1,5}")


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


def _cv_spans(original):
    rows = list(enumerate(original.splitlines()))
    first = next((index for index, line in rows if line.strip()), len(rows))
    header = []
    if first < len(rows) and not NON_CLAIMS.search(rows[first][1]):
        header.append(rows[first])
        first_contact = first + 1
        for row in rows[first_contact:first_contact + 3]:
            if not CONTACT.search(row[1]) or NON_CLAIMS.search(row[1]):
                break
            header.append(row)
    spans = []
    heading = None
    lead = []
    span = []
    for index, line in rows[first + len(header):]:
        label = line.strip().strip("# ").rstrip(":").casefold()
        is_bullet = bool(BULLET.match(line))
        is_heading = not is_bullet and (
            line.rstrip().endswith(":") or label in SECTION_NAMES or line.lstrip().startswith("#")
            or bool(NON_CLAIM_HEADING.match(label))
        )
        is_attribution = not is_bullet and not is_heading and index + 1 < len(rows) and (
            line == line.lstrip() and bool(ROLE_ATTRIBUTION.fullmatch(line.rstrip())) and BULLET.match(rows[index + 1][1])
        )
        if is_attribution:
            if span:
                spans.append((heading, lead, span))
                span = []
            lead = [(index, line)]
            continue
        if is_bullet and span and not lead and not BULLET.match(span[0][1]):
            lead, span = span, []
        elif not label or is_bullet or is_heading:
            if span:
                spans.append((heading, lead, span))
                span = []
        if not label or is_heading:
            lead = []
        if is_heading:
            heading = (index, line)
        elif label:
            span.append((index, line))
    if span:
        spans.append((heading, lead, span))
    return header, [
        (heading, lead, span) for heading, lead, span in spans
        if not (heading and NON_CLAIMS.search(heading[1]))
        and not NON_CLAIM_TEXT.search(" ".join(line for _, line in [*lead, *span]))
    ]


def _select(original, job, skills):
    keywords = _tokens(job["title"] + " " + job["description"][:12_000])
    important = set().union(*(_tokens(skill["value"]) for skill in skills))
    header, spans = _cv_spans(original)
    candidates = []
    for heading, lead, span in spans:
        words = _tokens(" ".join(line for _, line in span))
        score = 3 * len(words & important) + len(words & keywords)
        if score:
            candidates.append((score, heading, lead, span))
    ranked = sorted(candidates, key=lambda row: -row[0])[:8]
    selected = dict(header)
    for _, heading, lead, span in ranked:
        if heading:
            selected[heading[0]] = heading[1]
        selected.update(lead)
        selected.update(span)
    return [selected[index] for index in sorted(selected)]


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


def validate_draft_cv(draft):
    """Match complete spans in source order, including repeated text under different employers."""
    header, spans = _cv_spans(draft["original"])
    selected = draft["selected"]
    offset = 0
    consumed = set()
    matched = []
    for _, line in header:
        if offset < len(selected) and selected[offset] == line:
            offset += 1
    for index_in_cv, (heading, lead, span) in enumerate(spans):
        context = ([heading] if heading else []) + lead + span
        expected = [line for index, line in context if index not in consumed]
        if expected and selected[offset:offset + len(expected)] == expected:
            matched.append(index_in_cv)
            consumed.update(index for index, _ in context)
            offset += len(expected)
    if offset != len(selected):
        raise ValueError("Create and review a new draft to preserve the original CV context before exporting.")
    return matched


def export_draft(store, job_id, draft_id, cv_only=False):
    with store._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        draft = _read_draft(db, job_id, draft_id)
        if not draft:
            raise LookupError("Application draft not found.")
        if not draft["reviewed_at"]:
            raise ValueError("Review the application draft before exporting.")
        validate_draft_cv(draft)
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


def upcoming(store, *, now=None):
    now = now or datetime.now(IST)
    with store._connect() as db:
        rows = [dict(row) for row in db.execute("""
            SELECT 'followup' AS kind, f.id, f.job_id, f.due, f.note, j.title, j.company
            FROM application_followups f JOIN jobs j ON j.id = f.job_id
            WHERE f.completed_at IS NULL
        """)]
        jobs = db.execute(f"""SELECT {JOB_COLUMNS} FROM jobs
                              WHERE archived = 0 AND deadline <> '' AND stage IN ('saved', 'preparing')""")
        for job in jobs:
            if job["listing_state"] != "closed" and not deadline_passed(job["deadline"], now):
                due = local_deadline(job["deadline"])
                if due is None:
                    continue
                if isinstance(due, datetime):
                    due = due.date()
                rows.append({"kind": "deadline", "id": None, "job_id": job["id"], "due": due.isoformat(),
                             "note": "Application deadline", "title": job["title"], "company": job["company"]})
    return sorted(rows, key=lambda row: (row["due"], row["kind"], row["job_id"], row["id"] or 0))
