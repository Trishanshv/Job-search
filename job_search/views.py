from datetime import datetime, timedelta, timezone
from html import escape
from urllib.parse import urlencode

from .applications import MAX_CV
from .discovery import PROVIDERS
from .fit import FACT_FIELDS, MAX_DESCRIPTION, MAX_PROFILE, MODELS
from .matching import assess, filter_jobs, posting_evidence
from .models import APPLICATION_STAGES, FIT_LABELS, JOB_TYPES, STAGES


VIEWS = {"inbox": "All jobs", "shortlist": "Shortlist", "applications": "Applications", "archive": "Archive"}
IST = timezone(timedelta(hours=5, minutes=30), "IST")
LISTING_LABELS = {
    "open": "Seen on source", "possibly_closed": "Missing on latest scan",
    "closed": "Likely closed", "unknown": "Source not checked",
}
SOURCE_STATUS = {"complete": "Complete", "partial": "Partial", "failed": "Failed", None: "Unchecked"}


def layout(title, body, active=""):
    links = [("jobs", "/", "Workspace"), ("sources", "/sources", "Sources"),
             ("settings", "/settings", "Preferences"), ("monitor", "/monitor", "Monitor")]
    navigation = []
    for key, url, label in links:
        current = ' aria-current="page"' if active == key else ""
        navigation.append(f'<a href="{url}"{current}>{label}</a>')
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)} | Job Search</title><link rel="stylesheet" href="/assets/style.css"></head>
<body><header class="top"><div class="frame bar"><a class="brand" href="/">Job Search</a>
<nav aria-label="Main navigation">{" ".join(navigation)}</nav></div></header>
<main class="frame">{body}</main></body></html>"""


def form_token(token):
    return f'<input type="hidden" name="csrf_token" value="{escape(token)}">'


def _job_row(job, preferences):
    title = escape(job["title"])
    location = f' · {escape(job["location"])}' if job["location"] else ""
    fit = assess(job, preferences)
    closure = LISTING_LABELS[job["listing_state"]] if job["listing_state"] in {"closed", "possibly_closed"} else ""
    return f"""<li class="job-row">
<div><a class="job-title" href="/jobs/{job['id']}">{title}</a>
<div class="muted">{escape(job['company'])}{location}</div>
<div class="muted">{escape(closure)}</div></div>
<div class="badges"><span class="stage">{STAGES[job['stage']]}</span>
<span class="stage fit-{fit.status}">{FIT_LABELS[fit.status]}</span></div></li>"""


def _options(mapping, selected):
    return "".join(f'<option value="{key}"{" selected" if key == selected else ""}>{label}</option>'
                   for key, label in mapping.items())


def workspace(jobs, token, preferences, searches, view="inbox", search="", notice="", job_type="all", fit="all",
              url="", ranked=False):
    sections = {
        "inbox": [job for job in jobs if not job["archived"]],
        "shortlist": [job for job in jobs if not job["archived"] and job["stage"] in {"saved", "preparing"}],
        "applications": [job for job in jobs if not job["archived"] and job["stage"] in APPLICATION_STAGES],
        "archive": [job for job in jobs if job["archived"]],
    }
    tabs = []
    for name, label in VIEWS.items():
        query = urlencode({"view": name, "q": search, "type": job_type, "fit": fit,
                           "order": "fit" if ranked else "recent"})
        current = ' aria-current="page"' if name == view else ""
        tabs.append(f'<a href="/?{escape(query)}"{current}>{label} <span>{len(sections[name])}</span></a>')
    selected = filter_jobs(sections[view], preferences, search, job_type, fit)
    if selected:
        rows = f'<ul class="job-list">{"".join(_job_row(job, preferences) for job in selected)}</ul>'
    else:
        empty = "No jobs match these filters." if search or job_type != "all" or fit != "all" else "No jobs in this view yet."
        rows = f'<p class="empty">{empty}</p>'
    message = f'<p class="notice" role="status">{escape(notice)}</p>' if notice else ""
    token_input = form_token(token)
    saved_links = []
    for saved in searches:
        saved_links.append(f'''<li class="saved-row"><a href="/?view={view}&amp;saved={saved["id"]}">{escape(saved["name"])}</a>
<form method="post" action="/searches/{saved["id"]}/delete">{token_input}
<button class="secondary" aria-label="Delete saved search {escape(saved["name"])}">Delete</button></form></li>''')
    saved_list = f'<ul class="saved-list">{"".join(saved_links)}</ul>' if saved_links else ""
    type_options = _options({"all": "Any job type", **JOB_TYPES}, job_type)
    fit_options = _options({"all": "Any match status", **FIT_LABELS}, fit)
    order_options = _options({"recent": "Recently seen", "fit": "Fit and profile evidence"}, "fit" if ranked else "recent")
    return layout("Workspace", f"""
<div class="page-heading"><h1>Job workspace</h1><p><a href="/actions">Deadlines and follow-ups</a></p></div>
{message}
<div class="workspace"><section class="panel">
<nav class="tabs" aria-label="Job views">{''.join(tabs)}</nav>
<form class="search" action="/"><input type="hidden" name="view" value="{view}">
<label for="search">Search jobs</label><div class="search-line">
<input id="search" name="q" type="search" placeholder="Title, company or location" value="{escape(search)}" maxlength="200">
<button class="secondary">Search</button></div>
<div class="filters"><label for="job-type">Job type</label><select id="job-type" name="type">{type_options}</select>
<label for="fit-filter">Match status</label><select id="fit-filter" name="fit">{fit_options}</select>
<label for="job-order">Sort</label><select id="job-order" name="order">{order_options}</select></div></form>
{rows}
</section><aside class="tools" aria-label="Job intake">
<section class="panel intake"><h2>Add a job</h2>
<form method="post" action="/jobs">{token_input}
<label>Job title<input name="title" maxlength="240" required></label>
<label>Company<input name="company" maxlength="160" required></label>
<label>Location<input name="location" maxlength="240"></label>
<label>Posting link<input name="url" type="url" maxlength="4096" value="{escape(url)}"></label>
<label>Job description<textarea name="description" maxlength="100000" rows="3"></textarea></label>
<p class="help">Add a link, a description, or both.</p>
<button type="submit">Add job</button></form></section>
<section class="panel intake"><h2>Saved searches</h2>{saved_list}
<form method="post" action="/searches">{token_input}
<label>Name for applied filters<input name="name" required maxlength="80" placeholder="e.g. AI internships"></label>
<input type="hidden" name="keywords" value="{escape(search)}">
<input type="hidden" name="job_type" value="{job_type}">
<input type="hidden" name="fit" value="{fit}">
<button class="secondary">Save applied filters</button></form></section>
</aside></div>""", "jobs")


def _local_time(value):
    date = datetime.fromisoformat(value).astimezone(IST)
    return f'<time datetime="{escape(value)}">{date.strftime("%d %b %Y, %H:%M IST")}</time>'


def job_detail(job, history, token, preferences, observations, duplicates, analysis=None,
               draft=None, drafts=(), followups=()):
    job_id = job["id"]
    title, company, location = (escape(job[field]) for field in ("title", "company", "location"))
    posting = (f'<a class="button" href="{escape(job["url"])}" target="_blank" rel="noopener noreferrer">'
               'Open posting ↗</a>') if job["url"] else ""
    options = "".join(f'<option value="{key}"{" selected" if key == job["stage"] else ""}>{label}</option>'
                      for key, label in STAGES.items())
    items = []
    for event in reversed(history):
        note = f'<p class="preserve">{escape(event["note"])}</p>' if event["note"] else ""
        items.append(f"<li><strong>{STAGES[event['stage']]}</strong> "
                     f"<span class=\"muted\">{_local_time(event['created_at'])}</span>{note}</li>")
    timeline = f'<ol class="timeline">{"".join(items)}</ol>' if items else '<p class="muted">No stage changes yet.</p>'
    location = f" · {location}" if location else ""
    archived = bool(job["archived"])
    archive_text = "Restore job" if archived else "Archive job"
    archived_badge = ' <span class="stage">Archived</span>' if archived else ""
    description = escape(job["description"]) if job["description"] else "No description saved."
    employer_dates = "".join(f'<div><dt>{label}</dt><dd>{escape(job[field])}</dd></div>'
                             for field, label in (("posted_at", "Posted"), ("deadline", "Deadline")) if job[field])
    token_input = form_token(token)
    fit = assess(job, preferences)
    sources_list = "".join(
        f'<li><a href="{escape(item["url"])}" target="_blank" rel="noopener noreferrer">'
        f'{escape(item["company"])} · {PROVIDERS[item["provider"]]}</a>'
        f' <span>{escape(item["location"])}</span>'
        f' <span class="muted">{_local_time(item["last_seen"])}</span></li>'
        for item in observations
    )
    observed = f'<h3>Source links</h3><ul>{sources_list}</ul>' if sources_list else ""
    evidence = "".join(f'<div><dt>{label}</dt><dd>{escape(quote)}</dd></div>'
                       for label, quote in posting_evidence(job["description"]).items())
    excerpts = (f'<h3>From the posting</h3><dl>{evidence}</dl>'
                '<p class="help">Check requirements and optional qualifications in the full listing.</p>'
                if evidence else "")
    suggestion_links = "".join(
        f'<li><a href="/jobs/{item["id"]}">{escape(item["title"])}</a> · {escape(item["location"] or "Location unknown")}</li>'
        for item in duplicates
    )
    suggestions = (f'<section class="panel intake"><h2>Possible duplicates</h2>'
                   f'<ul>{suggestion_links}</ul></section>') if suggestion_links else ""
    return layout(job["title"], f"""
<a class="back" href="/">← Workspace</a>
<header class="page-heading detail-heading"><div><h1>{title}</h1>
<p class="muted">{company}{location}</p></div>{posting}</header>
<div class="workspace detail"><div class="tools">
<section class="panel intake"><h2>Job details</h2>
<dl><div><dt>Source</dt><dd>{escape(job["source"])}</dd></div>
<div><dt>Availability</dt><dd>{LISTING_LABELS[job["listing_state"]]}</dd></div>
<div><dt>First seen</dt><dd>{_local_time(job["first_seen"])}</dd></div>
<div><dt>Last seen</dt><dd>{_local_time(job["last_seen"])}</dd></div>{employer_dates}</dl>
<p class="match-summary"><span class="stage fit-{fit.status}">{FIT_LABELS[fit.status]}</span> {escape(fit.reason)}</p>
{observed}{excerpts}
<div class="preserve description">{description}</div></section>
{_fit_section(job, analysis, token)}
{_application_section(job_id, draft, drafts, token)}
<section class="panel intake"><h2>Application history</h2>{timeline}</section>
{suggestions}</div><aside class="tools"><section class="panel intake"><h2>Application stage{archived_badge}</h2>
<form method="post" action="/jobs/{job_id}/stage">{token_input}
<label for="job-stage">Stage</label><select id="job-stage" name="stage">{options}</select>
<label>Note <span class="muted">(optional)</span><textarea name="note" rows="4" maxlength="4000"></textarea></label>
<button type="submit">Save stage</button></form>
</section>{_followup_section(job_id, followups, token)}<section class="panel intake">
<form method="post" action="/jobs/{job_id}/archive">{token_input}
<input type="hidden" name="archived" value="{int(not archived)}">
<button class="secondary">{archive_text}</button></form></section></aside></div>""", "jobs")


def settings(preferences, token, saved=False):
    notice = '<p class="notice" role="status">Search preferences saved.</p>' if saved else ""
    return layout("Search preferences", f"""
<div class="page-heading"><h1>Search preferences</h1></div>{notice}
<p class="match-summary"><a href="/fit-profile">Edit profile facts and local model</a></p>
<p class="match-summary"><a href="/cv">Manage verified CV text</a></p>
<section class="panel intake narrow">
<form method="post" action="/settings">{form_token(token)}
<label>Target roles<input name="roles" maxlength="500" value="{escape(preferences["roles"])}" required></label>
<label>Target locations<input name="locations" maxlength="500" value="{escape(preferences["locations"])}" required></label>
<label>Maximum years of experience<input name="max_years" type="number" min="0" max="30"
 value="{preferences['max_years']}" required></label>
<p class="help">The inbox uses these preferences for match labels. Use Review to see jobs with uncertain eligibility.</p>
<button type="submit">Save preferences</button></form></section>""", "settings")


def fit_profile(profile, token, saved=False):
    notice = '<p class="notice" role="status">Local profile saved.</p>' if saved else ""
    return layout("Local fit profile", f'''
<a class="back" href="/settings">← Preferences</a>
<div class="page-heading"><h1>Local fit profile</h1></div>{notice}
<section class="panel intake narrow">
<form method="post" action="/fit-profile">{form_token(token)}
<label for="fit-model">Ollama model</label><select id="fit-model" name="model">
{_options({name: name for name in MODELS}, profile["model"])}</select>
<label for="fit-facts">Profile facts</label>
<textarea id="fit-facts" name="facts" rows="13" maxlength="{MAX_PROFILE}">{escape(profile["facts"])}</textarea>
<p class="help">Add facts you can verify, such as skills, projects, graduation year and experience.
The analysis uses the Ollama service on this PC.</p>
<button type="submit">Save local profile</button></form></section>''', "settings")


def cv_profile(cv, token, saved=False):
    notice = '<p class="notice" role="status">CV revision saved.</p>' if saved else ""
    revision = f'<p class="muted">Current revision {cv["id"]}</p>' if cv else ""
    original = cv["original"] if cv else ""
    return layout("Verified CV", f'''
<a class="back" href="/settings">← Preferences</a>
<div class="page-heading"><h1>Verified CV</h1></div>{notice}
<section class="panel intake narrow">{revision}
<form method="post" action="/cv">{form_token(token)}
<label for="cv-original">Original CV text</label>
<textarea id="cv-original" name="original" rows="16" maxlength="{MAX_CV}" required>{escape(original)}</textarea>
<p class="help">Paste text you have verified. Keep section headings and context. Saving a revision leaves previous drafts tied to their originals.</p>
<button type="submit">Save verified CV</button></form></section>''', "settings")


def _application_section(job_id, draft, drafts, token):
    token_input = form_token(token)
    links = " · ".join(f'<a href="/jobs/{job_id}?draft={item["id"]}#application-draft">Draft {item["id"]}</a>'
                       for item in drafts[:15])
    current = ""
    if draft:
        draft_id = draft["id"]
        selected = escape("\n".join(draft["selected"]))
        sections = ""
        for field, heading in (("fit", "Fit brief"), ("answers", "Application answer drafts"),
                               ("interview", "Interview questions")):
            items = "".join(f"<li>{escape(line)}</li>" for line in draft[field])
            sections += f"<h3>{heading}</h3><ul>{items}</ul>"
        sections += f'<h3>Recruiter draft</h3><p class="preserve">{escape(draft["recruiter"])}</p>'
        if draft["reviewed_at"]:
            review = f'''<p class="muted">Reviewed {_local_time(draft["reviewed_at"])}</p>
<form method="post" action="/jobs/{job_id}/drafts/{draft_id}/export">{token_input}
<button class="secondary">Export application package</button>
<button class="secondary" name="format" value="cv">Export CV text</button></form>'''
        else:
            review = f'''<form method="post" action="/jobs/{job_id}/drafts/{draft_id}/review">{token_input}
<button>Mark reviewed</button></form>'''
        current = f'''<p class="muted">Draft {draft_id} · CV revision {draft["cv_revision"]}</p>
<div class="draft-compare"><div><h3>Original CV</h3><div class="preserve cv-text">{escape(draft["original"])}</div></div>
<div><h3>Tailored CV</h3><div class="preserve cv-text">{selected}</div></div></div>
{sections}{review}'''
    return f'''<section class="panel intake" id="application-draft"><h2>Application prep</h2>
<p><a href="/cv">Edit verified CV</a></p>
<form method="post" action="/jobs/{job_id}/draft">{token_input}<button class="secondary">Create application draft</button></form>
<p class="help">{links}</p>{current}</section>'''


def _followup_section(job_id, followups, token):
    token_input = form_token(token)
    rows = []
    for followup in followups:
        done = '<small>Completed</small>' if followup["completed_at"] else f'''
<form method="post" action="/jobs/{job_id}/followups/{followup["id"]}/complete">{token_input}
<button class="secondary">Mark complete</button></form>'''
        rows.append(f'<li><strong>{escape(followup["due"])}</strong> · {escape(followup["note"])} {done}</li>')
    history = f'<ul class="timeline">{"".join(rows)}</ul>' if rows else ""
    return f'''<section class="panel intake" id="follow-ups"><h2>Follow-ups</h2>{history}
<form method="post" action="/jobs/{job_id}/followups">{token_input}
<label>Due date<input type="date" name="due" required></label>
<label>Follow-up note<textarea name="note" rows="2" maxlength="800" required></textarea></label>
<button class="secondary">Add follow-up</button></form></section>'''


def application_actions(rows):
    today = datetime.now(IST).date().isoformat()
    items = []
    for item in rows:
        label = "Deadline" if item["kind"] == "deadline" else "Follow-up"
        overdue = ' <span class="stage fit-review">Overdue</span>' if item["due"] < today else ""
        items.append(f'''<li class="job-row"><div><a href="/jobs/{item["job_id"]}">{escape(item["title"])}</a>
<div class="muted">{escape(item["company"])}</div><p>{escape(item["note"])}</p></div>
<div>{label} · <time datetime="{escape(item["due"])}">{escape(item["due"])}</time>{overdue}</div></li>''')
    content = f'<ul class="job-list">{"".join(items)}</ul>' if items else '<p class="empty">No deadlines or follow-ups.</p>'
    return layout("Deadlines and follow-ups", f'''
<a class="back" href="/">← Workspace</a><div class="page-heading"><h1>Deadlines and follow-ups</h1></div>
<section class="panel">{content}</section>''', "jobs")


def _fit_section(job, analysis, token):
    job_id = job["id"]
    details = analysis or {}
    status = details.get("status")
    report = details.get("report")
    override = details.get("override") or {}
    override_status = (f'<p>Your fit label <span class="stage">{FIT_LABELS[override["label"]]}</span></p>'
                       if override.get("label") else "")
    state = ""
    if status in {"pending", "running"}:
        state = (f'<p role="status">Analysis {"queued" if status == "pending" else "running"}.</p>'
                 f'<a href="/jobs/{job_id}">Refresh analysis status</a>')
    elif status == "failed":
        state = f'<p class="notice" role="status">{escape(details["error"])}</p>'
    evidence = ""
    if report:
        evidence = f'<p>Analyzed with <strong>{escape(details["model"])}</strong></p>'
        if len(job["description"]) > MAX_DESCRIPTION:
            evidence += '<p class="muted">Analysis used an excerpt of the job description.</p>'
        facts = []
        for field in FACT_FIELDS:
            claim = report[field]
            quote = f'<q>{escape(claim["evidence"])}</q>' if claim["evidence"] else ""
            facts.append(f'<div><dt>{field.title()}</dt><dd>{escape(claim["value"])} {quote}</dd></div>')
        evidence += f'<dl class="fit-facts">{"".join(facts)}</dl>'
        for key, title in (("skills", "Skills in the posting"), ("gaps", "Requirements to verify"),
                           ("matches", "Profile overlap")):
            rows = []
            for item in report[key]:
                if key == "matches":
                    rows.append(f'<li><strong>{escape(item["requirement"])}</strong><br>'
                                f'Job <q>{escape(item["job_evidence"])}</q><br>'
                                f'Profile <q>{escape(item["profile_evidence"])}</q></li>')
                else:
                    rows.append(f'<li>{escape(item["value"])} <q>{escape(item["evidence"])}</q></li>')
            if rows:
                evidence += f'<h3>{title}</h3><ul>{"".join(rows)}</ul>'
    labels = _options({"": "No override", **FIT_LABELS}, override.get("label", ""))
    token_input = form_token(token)
    action = ""
    if status not in {"pending", "running"}:
        action = f'''<form method="post" action="/jobs/{job_id}/fit">{token_input}
<button class="secondary">Analyze fit</button>
{('<button class="secondary" name="force" value="1">Re-analyze without cache</button>' if report else '')}</form>'''
    return f'''<section class="panel intake"><h2>Local fit analysis</h2>
<p><a href="/fit-profile">Profile facts and model</a></p>{override_status}{state}{evidence}{action}
<details><summary>Your fit label and notes</summary>
<form method="post" action="/jobs/{job_id}/fit-override">{token_input}
<label for="fit-label">Your label</label><select id="fit-label" name="label">{labels}</select>
<label for="fit-note">Your note</label><textarea id="fit-note" name="note" maxlength="600" rows="2">{escape(override.get("note", ""))}</textarea>
<button class="secondary">Save fit note</button></form></details></section>'''


def source_registry(sources, token, notice=""):
    token_input = form_token(token)
    rows = []
    for source in sources:
        checked = _local_time(source["checked_at"]) if source["checked_at"] else "Awaiting first check"
        last_complete = ""
        if source["last_complete"] and source["status"] != "complete":
            last_complete = f'<br>Last complete scan {_local_time(source["last_complete"])}'
        count = f' · {source["count"]} postings' if source["count"] is not None else ""
        message = f'<br>{escape(source["message"])}' if source["message"] else ""
        rows.append(f'''<li class="job-row"><div><strong>{escape(source["company"])}</strong>
<div class="muted">{PROVIDERS[source["provider"]]} · {SOURCE_STATUS[source["status"]]}{count}<br>
{checked}{last_complete}{message}</div></div>
<form method="post" action="/sources/{source["id"]}/scan">{token_input}
<button class="secondary" aria-label="Scan {escape(source["company"])}">Scan</button></form></li>''')
    message = f'<p class="notice" role="status">{escape(notice)}</p>' if notice else ""
    return layout("Sources", f'''
<div class="page-heading"><h1>Job sources</h1></div>{message}
<div class="workspace"><section class="panel">
<div class="intake source-heading"><h2>Employer boards</h2><form method="post" action="/sources/scan">
{token_input}<button>Scan all boards</button></form></div>
<ul class="job-list">{"".join(rows)}</ul></section>
<aside class="tools"><section class="panel intake"><h2>Add an employer board</h2>
<form method="post" action="/sources">{token_input}
<label for="provider">Provider</label><select id="provider" name="provider">{_options({"auto": "Detect from board link", **PROVIDERS}, "greenhouse")}</select>
<label>Company<input name="company" maxlength="160" required></label>
<label>Board name or link<input name="token" maxlength="4096" placeholder="e.g. sigmoid" required></label>
<p class="help">Choose Detect for official board links including Workday and Keka. For a smaller site,
choose Employer career page and paste its public HTTPS careers URL. These pages show sightings only.
They cannot mark jobs closed. Workday and career pages run at most every 30 minutes automatically.
Keka and SmartRecruiters run at most every 15 minutes.</p>
<button type="submit">Add board</button></form></section>
<section class="panel intake"><h2>Other job boards</h2>
<p><a href="/imports">Import a job alert, career-page listing or JobOps export</a></p>
<p class="help">Use saved searches on these sites and paste promising postings into the workspace.</p>
<ul><li><a href="https://www.linkedin.com/jobs/">LinkedIn</a></li>
<li><a href="https://in.indeed.com/">Indeed India</a></li>
<li><a href="https://www.naukri.com/free-job-alerts">Naukri</a></li>
<li><a href="https://wellfound.com/location/india">Wellfound</a></li>
<li><a href="https://www.ycombinator.com/jobs/role/software-engineer/india">YC Work at a Startup</a></li>
<li><a href="https://internshala.com/internships/">Internshala</a></li>
<li><a href="https://unstop.com/internships">Unstop</a></li>
<li><a href="https://cutshort.io/jobs">Cutshort</a></li>
<li><a href="https://www.instahyre.com/">Instahyre</a></li></ul></section></aside></div>''', "sources")


def imports(token, *, mail_links=None, remote=None):
    token_input = form_token(token)
    preview = ""
    if mail_links is not None:
        rows = "".join(f'<li><a href="/?{escape(urlencode({"url": url}))}">Add {escape(label)} job</a> '
                       f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">Open posting</a></li>'
                       for label, url in mail_links)
        preview = (f'<section class="panel intake"><h2>Job links from this email</h2>'
                   f'{f"<ul>{rows}</ul>" if rows else "<p>No supported direct job links were found.</p>"}</section>')
    if remote is not None:
        rows = "".join(f'<li><strong>{escape(title)}</strong> · {escape(company)} '
                       f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">Apply</a></li>'
                       for title, company, url in remote)
        preview = (f'<section class="panel intake"><h2>Remote job preview</h2>'
                   f'<p>Source <a href="https://himalayas.app/">Himalayas</a>. Listings are checked on demand.</p>'
                   f'{f"<ul>{rows}</ul>" if rows else "<p>No current listings in this preview.</p>"}</section>')
    return layout("Import leads", f'''
<a class="back" href="/sources">← Sources</a><div class="page-heading"><h1>Import leads</h1></div>
<div class="tools">{preview}
<section class="panel intake"><h2>Saved-search email</h2>
<p class="help">Paste the original email source. Supported direct links open a prefilled job form. The email is processed locally and discarded.</p>
<form method="post" action="/imports/mail">{token_input}
<label>Email source<textarea name="content" rows="4" required></textarea></label>
<button type="submit">Find job links</button></form></section>
<section class="panel intake"><h2>Employer JobPosting data</h2>
<form method="post" action="/imports/jsonld">{token_input}
<label>Employer posting URL<input name="url" type="url" required></label>
<label>JobPosting JSON-LD or page source<textarea name="content" rows="4" required></textarea></label>
<button type="submit">Import postings</button></form></section>
<section class="panel intake"><h2>JobOps export</h2>
<p class="help">Paste the JSON response from your signed-in JobOps jobs API.</p>
<form method="post" action="/imports/jobops">{token_input}
<label>Jobs JSON<textarea name="content" rows="4" required></textarea></label>
<button type="submit">Import JobOps jobs</button></form></section>
<section class="panel intake"><h2>Himalayas remote jobs</h2><form method="post" action="/imports/remote">{token_input}
<button class="secondary" type="submit">Preview India-eligible jobs</button></form></section>
</div>''', "sources")


def pilot(summary, token, saved=False):
    heading = '<div class="page-heading"><div><h1>Seven-day pilot</h1><a href="/monitor">← Monitor</a></div></div>'
    if summary["state"] == "not_started":
        return layout("Pilot", f"""{heading}
<section class="panel"><p>Measure new matches, alert delivery and time spent on applications over the next seven days.</p>
<form method="post" action="/pilot/start">{form_token(token)}<button>Start pilot</button></form></section>""", "monitor")

    running = summary["state"] == "running"
    status = "Collecting results" if running else "Observation window ended"
    notice = '<p class="notice" role="status">Observation saved.</p>' if saved else ""
    no_samples = "Awaiting samples" if running else "No samples recorded"
    latency = summary["latency_median_seconds"]
    if latency is None:
        latency = "Awaiting deliveries" if running else "No deliveries recorded"
    else:
        latency = f"{latency:g} seconds"
    effort = []
    for kind, label in (("manual", "Manual workflow"), ("app", "Job Search workflow")):
        value = summary[f"{kind}_median_minutes"]
        measure = f"{value:g} minutes · {summary[f'{kind}_samples']} samples" if value is not None else no_samples
        effort.append(f"<dt>{label} median</dt><dd>{measure}</dd>")
    found, missed = summary["coverage_found"], summary["coverage_missed"]
    coverage = f"{found} found · {missed} missed" if found or missed else no_samples
    rows = "".join(f"""<tr><th scope="row">{escape(row['company'])} · {escape(row['provider'])}</th>
<td>{row['relevant']} of {row['discovered']}</td><td>{row['complete']}</td><td>{row['partial']}</td>
<td>{row['failed']}</td></tr>""" for row in summary["sources"])
    forms = ""
    if running:
        hidden = form_token(token)
        forms = f"""
<section class="panel"><h2>Log an observation</h2>
<p>Time comparable searches from the first search to an application ready for your review.
For coverage, check one newly posted eligible job at a time against the inbox after its board has had time to scan.</p>
<form method="post" action="/pilot/sample">{hidden}
<label>Workflow <select name="kind"><option value="manual">Manual</option><option value="app">Job Search</option></select></label>
<label>Minutes <input name="minutes" type="number" min="0.1" max="1440" step="0.1" required></label>
<button>Log time</button></form>
<form method="post" action="/pilot/sample">{hidden}<input type="hidden" name="kind" value="coverage">
<label>Coverage <select name="result"><option value="found">Found in inbox</option><option value="missed">Missed</option></select></label>
<button>Log coverage</button></form>
<form method="post" action="/pilot/sample">{hidden}<input type="hidden" name="kind" value="duplicate">
<input type="hidden" name="result" value="observed"><button class="secondary">Report duplicate push</button></form>
</section>"""
    return layout("Pilot", f"""{heading}{notice}
<section class="panel"><h2>{status}</h2>
<p>{_local_time(summary['start'])} to {_local_time(summary['end'])}</p>
<dl><dt>Alerts accepted by ntfy for new leads</dt><dd>{summary['sent']}</dd>
<dt>Median discovery-to-acceptance time</dt><dd>{latency}</dd>
<dt>Duplicate pushes reported</dt><dd>{summary['duplicate_reports']}</dd>
<dt>Manually checked eligible postings</dt><dd>{coverage}</dd>{''.join(effort)}</dl></section>
{forms}
<section class="panel"><h2>Board results</h2>
<p>New postings count once, for the source that first discovered them. Matches use the alert rules in effect when discovered.</p>
<div class="table-wrap"><table><thead><tr><th scope="col">Source</th><th scope="col">New matches / leads</th>
<th scope="col">Complete scans</th><th scope="col">Partial scans</th><th scope="col">Failed scans</th></tr></thead>
<tbody>{rows}</tbody></table></div></section>""", "monitor")


def monitoring(settings, cycles, alerts, token, notice=""):
    token_input = form_token(token)
    status = "Active" if settings["enabled"] else "Paused"
    topic = settings["topic"]
    checked = " checked" if settings["enabled"] else ""
    endpoint = (f'<p>Phone topic <code class="wrap">{escape(topic)}</code></p>'
                f'<p><a href="https://ntfy.sh/{escape(topic)}" target="_blank" '
                'rel="noopener noreferrer">Open my ntfy topic</a></p>') if topic else ""
    cycles_list = "".join(f'<li>{_local_time(item["finished_at"])} · {escape(item["detail"])}</li>' for item in cycles)
    cycle_history = f'<ol class="timeline">{cycles_list}</ol>' if cycles_list else '<p class="muted">No worker runs yet.</p>'
    alert_list = "".join(
        f'<li><a href="/jobs/{item["job_id"]}">{escape(item["title"])}</a> · {escape(item["company"])}<br>'
        f'{item["status"].title()} · {item["attempts"]} attempts <span class="muted">{escape(item["last_error"])}</span></li>'
        for item in alerts)
    deliveries = f'<ol class="timeline">{alert_list}</ol>' if alert_list else '<p class="muted">No alerts queued yet.</p>'
    banner = f'<p class="notice" role="status">{escape(notice)}</p>' if notice else ""
    return layout("Monitor", f'''
<div class="page-heading"><h1>Job monitor</h1></div>{banner}
<div class="workspace"><div class="tools">
<section class="panel intake"><h2>Worker activity</h2><p class="match-summary">Monitoring <strong>{status}</strong></p>
{cycle_history}</section>
<section class="panel intake"><h2>Phone alerts</h2>{deliveries}</section>
</div><aside class="tools">
<section class="panel intake"><h2>Monitoring settings</h2>{endpoint}
<p class="help">Install <a href="https://docs.ntfy.sh/subscribe/phone/" target="_blank" rel="noopener noreferrer">ntfy on your phone</a>,
allow notifications, and subscribe to this topic on ntfy.sh before sending a test.</p>
<form method="post" action="/monitor/settings">{token_input}
<label class="check"><input type="checkbox" name="enabled" value="1"{checked}> Enable monitoring</label>
<label>Scan interval (minutes)<input name="interval_minutes" type="number" min="5" max="240" value="{settings["interval_minutes"]}" required></label>
<label>ntfy topic<input name="topic" autocomplete="off" placeholder="Leave blank to keep or create a topic" maxlength="90"></label>
<button type="submit">Save monitor settings</button></form></section>
<section class="panel intake"><form method="post" action="/monitor/run">{token_input}<button>Check boards now</button></form>
<form method="post" action="/monitor/test">{token_input}<button class="secondary">Send test notification</button></form>
<a href="/pilot">Seven-day pilot</a>
</section></aside></div>''', "monitor")
