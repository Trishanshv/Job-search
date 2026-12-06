from datetime import datetime, timedelta, timezone
from html import escape
from urllib.parse import urlencode

from .models import APPLICATION_STAGES, STAGES


VIEWS = {"inbox": "All jobs", "shortlist": "Shortlist", "applications": "Applications", "archive": "Archive"}
IST = timezone(timedelta(hours=5, minutes=30), "IST")


def layout(title, body, active=""):
    links = [("jobs", "/", "Workspace"), ("settings", "/settings", "Search preferences")]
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


def _job_row(job):
    title = escape(job["title"])
    location = f' · {escape(job["location"])}' if job["location"] else ""
    return f"""<li class="job-row">
<div><a class="job-title" href="/jobs/{job['id']}">{title}</a>
<div class="muted">{escape(job['company'])}{location}</div></div>
<span class="stage">{STAGES[job['stage']]}</span></li>"""


def workspace(jobs, token, view="inbox", search="", notice=""):
    sections = {
        "inbox": [job for job in jobs if not job["archived"]],
        "shortlist": [job for job in jobs if not job["archived"] and job["stage"] in {"saved", "preparing"}],
        "applications": [job for job in jobs if not job["archived"] and job["stage"] in APPLICATION_STAGES],
        "archive": [job for job in jobs if job["archived"]],
    }
    tabs = []
    for name, label in VIEWS.items():
        query = urlencode({"view": name, "q": search}) if search else urlencode({"view": name})
        current = ' aria-current="page"' if name == view else ""
        tabs.append(f'<a href="/?{escape(query)}"{current}>{label} <span>{len(sections[name])}</span></a>')
    selected = sections[view]
    if search:
        terms = search.casefold().split()
        selected = [job for job in selected
                    if all(term in f"{job['title']} {job['company']} {job['location']}".casefold() for term in terms)]
    if selected:
        rows = f'<ul class="job-list">{"".join(map(_job_row, selected))}</ul>'
    else:
        empty = "No jobs match this search." if search else "No jobs in this view yet."
        rows = f'<p class="empty">{empty}</p>'
    message = f'<p class="notice" role="status">{escape(notice)}</p>' if notice else ""
    token_input = form_token(token)
    return layout("Workspace", f"""
<div class="page-heading"><h1>Job workspace</h1></div>
{message}
<div class="workspace"><section class="panel">
<nav class="tabs" aria-label="Job views">{''.join(tabs)}</nav>
<form class="search" action="/"><input type="hidden" name="view" value="{view}">
<label for="search">Search jobs</label><div class="search-line">
<input id="search" name="q" type="search" placeholder="Title, company or location" value="{escape(search)}" maxlength="200">
<button class="secondary">Search</button></div></form>
{rows}
</section><aside class="tools" aria-label="Job intake">
<section class="panel intake"><h2>Add a job</h2>
<form method="post" action="/jobs">{token_input}
<label>Job title<input name="title" maxlength="240" required></label>
<label>Company<input name="company" maxlength="160" required></label>
<label>Location<input name="location" maxlength="240"></label>
<label>Posting link<input name="url" type="url" maxlength="4096"></label>
<label>Job description<textarea name="description" maxlength="100000" rows="3"></textarea></label>
<p class="help">Add a link, a description, or both.</p>
<button type="submit">Add job</button></form></section>
<section class="panel intake"><h2>Import a Greenhouse board</h2>
<form method="post" action="/sources/greenhouse">{token_input}
<label>Company<input name="company" maxlength="160" required></label>
<label>Board name<input name="token" maxlength="100" placeholder="e.g. sigmoid" required></label>
<button class="secondary" type="submit">Import board</button></form></section>
</aside></div>""", "jobs")


def _local_time(value):
    date = datetime.fromisoformat(value).astimezone(IST)
    return f'<time datetime="{escape(value)}">{date.strftime("%d %b %Y, %H:%M IST")}</time>'


def job_detail(job, history, token):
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
    return layout(job["title"], f"""
<a class="back" href="/">← Workspace</a>
<header class="page-heading detail-heading"><div><h1>{title}</h1>
<p class="muted">{company}{location}</p></div>{posting}</header>
<div class="workspace detail"><div class="tools">
<section class="panel intake"><h2>Job details</h2>
<dl><div><dt>Source</dt><dd>{escape(job["source"])}</dd></div>
<div><dt>First seen</dt><dd>{_local_time(job["first_seen"])}</dd></div>
<div><dt>Last seen</dt><dd>{_local_time(job["last_seen"])}</dd></div>{employer_dates}</dl>
<div class="preserve description">{description}</div></section>
<section class="panel intake"><h2>Application history</h2>{timeline}</section>
</div><aside class="tools"><section class="panel intake"><h2>Application stage{archived_badge}</h2>
<form method="post" action="/jobs/{job_id}/stage">{token_input}
<label for="job-stage">Stage</label><select id="job-stage" name="stage">{options}</select>
<label>Note <span class="muted">(optional)</span><textarea name="note" rows="4" maxlength="4000"></textarea></label>
<button type="submit">Save stage</button></form>
</section><section class="panel intake">
<form method="post" action="/jobs/{job_id}/archive">{token_input}
<input type="hidden" name="archived" value="{int(not archived)}">
<button class="secondary">{archive_text}</button></form></section></aside></div>""", "jobs")


def settings(preferences, token, saved=False):
    notice = '<p class="notice" role="status">Search preferences saved.</p>' if saved else ""
    return layout("Search preferences", f"""
<div class="page-heading"><h1>Search preferences</h1></div>{notice}
<section class="panel intake narrow">
<form method="post" action="/settings">{form_token(token)}
<label>Target roles<input name="roles" maxlength="500" value="{escape(preferences["roles"])}" required></label>
<label>Target locations<input name="locations" maxlength="500" value="{escape(preferences["locations"])}" required></label>
<label>Maximum years of experience<input name="max_years" type="number" min="0" max="30"
 value="{preferences['max_years']}" required></label>
<p class="help">These preferences are saved for matching in a later phase. Manual and board imports appear in the inbox.</p>
<button type="submit">Save preferences</button></form></section>""", "settings")
