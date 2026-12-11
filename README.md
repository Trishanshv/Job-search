# Job Search

A local Windows workspace for finding software, AI/ML and data internships and entry-level jobs in India, including remote roles open to applicants in India.

**Project status** · Six employer-board providers, saved searches, quiet ntfy alerts, local fit analysis, and application preparation are available. The seven-day pilot measures lead coverage, delivery and effort.

## Run the local workspace

From the repository folder on Windows with Python 3.11 or newer:

```powershell
python -m job_search serve --open
```

The workspace opens at [http://127.0.0.1:8765](http://127.0.0.1:8765). Press **Ctrl+C** in the launch terminal to stop it. The app stores its database in `%LOCALAPPDATA%\JobSearch\workspace.sqlite3`. Existing workspaces migrate on startup.

1. Open **Sources** and scan a starter employer board or choose **Scan all boards**. To add your own, paste its official board link and choose **Detect from board link**, or select a provider and enter the board name. Paste individual jobs from other sites in **Add a job**.
2. Use **Preferences** to set target roles, locations and experience. Apply inbox filters for job type, keywords and match status, then use **Save applied filters** to reuse the search. **Review** identifies uncertainty such as a remote role with no supported country stated.
3. Open a job and set its stage to **Saved**, **Applied** or **Interview**. Each change and note is saved. The **Applications** and **Archive** views retain tracked jobs even if the source later stops listing them.

The source screen distinguishes complete, partial and failed scans. Two complete misses on every known direct source mark a posting **Likely closed**. A later sighting restores its availability and leaves application history intact.

**Sources → Import a job alert, career-page listing or JobOps export** adds these options:

- Paste an original saved-search email from LinkedIn, Indeed, Naukri or Wellfound. Direct job links open a prefilled intake form. Review links and add the job details before saving. Redirect and tracking-only links may be omitted.
- Paste a specific employer posting's URL and its JobPosting JSON-LD or page source. The importer reads the pasted data locally.
- Paste your JobOps `GET /api/jobs` JSON response after signing in to your own local JobOps instance. The importer accepts the jobs list or its API response envelope.
- Preview current India-eligible listings from Himalayas. The preview links to its source and uses its original application links.

SmartRecruiters, Personio and Workable sit alongside Greenhouse, Lever and Ashby. Workable sightings can discover jobs. Absence from its widget alone provides no closure evidence.

## Enable quiet monitoring

1. Install the [ntfy phone app](https://docs.ntfy.sh/subscribe/phone/) and allow notifications. On the dashboard's **Monitor** page, save your settings to create a topic or enter an existing topic. Add that topic to the phone app using the `ntfy.sh` server. Keep the topic name to yourself.
2. In PowerShell, register the background task from the repository:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Install-Monitor.ps1
   ```

3. Enable monitoring on the **Monitor** page, then select **Send test notification**. The test opens a saved employer posting when one is available. Use the activity and alert records to diagnose failures.
4. For Windows desktop alerts, open your topic on the [ntfy web app](https://ntfy.sh/) in Chrome and allow desktop notifications in ntfy, Chrome and Windows. Use the same topic as the phone.

The task runs through `pythonw.exe` while Windows is awake, online and signed in. It wakes the worker every minute to check which sources are due. Most sources default to five minutes. SmartRecruiters uses at least 15 minutes. Failures back off. The first usable scan per source establishes a quiet baseline. Later matching jobs are queued for delivery, with retries for up to 48 hours. A connection failure after ntfy accepted a request can lead to a repeat notification.

Clear **Enable monitoring** in the dashboard to pause scans and phone alerts. For another workspace database, pass the same file as `-Database` to the installer and `--db` when launching the dashboard.

Rerun the installer after moving the repository or changing Python installations. It updates the existing task. To remove the background task, run `Unregister-ScheduledTask -TaskName 'Job Search Quiet Monitor' -Confirm:$false` in PowerShell. Your workspace remains in its local database.

## Run local fit analysis

Start [Ollama for Windows](https://docs.ollama.com/windows) on this PC with cloud features disabled. The workspace uses the loopback endpoint `127.0.0.1:11434` and supports `qwen3:4b` or `llama3.2:3b`.

1. Open **Preferences → Edit profile facts and local model**. Save concise, verifiable facts about your skills, projects and experience.
2. Open a job and select **Analyze fit**. The report queues in the background while discovery and alerts continue.
3. Refresh the job to see quoted evidence, profile overlap and requirements to check. Use **Your fit label and notes** to record your own decision. The **Fit and profile evidence** sort ranks analyzed jobs within the existing rule-based match groups.

Reports are cached by posting, profile, model digest and report version. Changing the posting or profile hides the previous result until re-analysis. Use **Re-analyze without cache** to rerun a completed report. When Ollama is unavailable, the inbox and phone alerts still use the rule-based matcher.

To back up the current workspace and open a restored copy:

```powershell
python -m job_search backup .\job-search-backup.sqlite3
python -m job_search --db .\job-search-restored.sqlite3 restore .\job-search-backup.sqlite3
python -m job_search --db .\job-search-restored.sqlite3 serve --open
```

Backup and restore expect a new destination file. The snapshot contains your profile, application history and notification settings. Keep it private. Before using a restored copy for an isolated check, pause its monitor settings with `python -m job_search --db .\job-search-restored.sqlite3 monitor-configure --pause`. Stop the first server before starting another on the same port.

## Prepare an application

1. Open **CV profile** from the workspace and paste the plain-text CV you can verify. Saving changed text creates a revision.
2. Open a job and choose **Prepare draft**. Review the selected CV text alongside your original. The draft includes a fit brief, answer prompts, recruiter outreach and interview preparation. Run **Analyze fit** first if you want a current Ollama report included.
3. Mark the draft reviewed and download the application Markdown or selected CV text. Use the exports as editable working documents before submitting.
4. Set the application stage and add a dated follow-up. Open **Actions** to see deadlines and outstanding follow-ups. Each draft and export retains its CV revision and posting details.

## Measure the seven-day pilot

Open **Monitor → Seven-day pilot** to see the current report. On a new workspace, choose **Start pilot** once, or run `python -m job_search pilot-start`. `python -m job_search pilot-status` prints the report as JSON.

The report credits a new posting to the first board that discovers it. It counts rule matches and measures discovery-to-acceptance time for new postings acknowledged by ntfy. Phone or desktop receipt and duplicate notifications can be checked on the devices. Delivery latency starts at local discovery, so it excludes the time between employer publication and discovery.

During the pilot, log comparable manual and Job Search sessions from the start of a search through preparing one application for review. For a coverage check, find a newly posted eligible job independently and record whether the inbox found it after the source had time to scan. Report each duplicate push you receive. The dashboard shows the sample counts beside the medians, and records are local to the workspace.

## What the app does

1. **Find jobs.** Bring direct employer postings and optional job-board saved searches into one inbox. Keep the original link, flag likely duplicates and show when each source was last checked.
2. **Send timely alerts.** Run a quiet Windows background worker and send matching jobs to your phone through ntfy. The local worker checks sources while your PC is awake and online.
3. **Explain fit and prepare applications.** Use your verified CV and, when available, the local Ollama fit report to prepare drafts for review and export.
4. **Track outcomes.** Keep deadlines, assessments, interviews and follow-ups in one application timeline. You review and submit each application.

## How it will be built

The app will use Python collectors, SQLite and a dashboard served on localhost. Fast job checks and notifications will run independently of the local model. Optional connections to job boards or email will depend on the account and source you choose. CVs, profile facts and application history will be stored locally by default.

The [build tracker](tracker.md) defines the phases, exit checks and exact integration points for JobOps, Career Ops, Scout Engine, India Tech Internships Tracker and the original Windows monitor. It records which code can be adapted, which interfaces to call and which behaviors to use as design references.

The [upstream audit and implementation plan](docs/upstream-audit.md) compares the four upstream projects, prioritizes fixes, and links file-level changes, regression tests and GitHub issues.

## Development workflow

- Add unit tests while implementing each feature. Use fixtures for source payloads, deduplication, stage changes and retry behavior.
- Run the feature tests and relevant regression checks before committing. Add integration and end-to-end checks when a feature crosses a database, API, Windows task or notification boundary.
- Commit each verified feature. Push the tested commits to GitHub after the phase exit checks pass.
- Record verification results and any device or account checks still pending in the tracker.

```powershell
python -m pip install pytest
python -m pytest -q
```

Run the optional browser smoke test with Playwright and Microsoft Edge installed:

```powershell
python -m pip install playwright
$env:JOB_SEARCH_BROWSER = 'msedge'
python -m pytest -q
Remove-Item Env:JOB_SEARCH_BROWSER
```
