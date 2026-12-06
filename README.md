# Job Search

A local Windows workspace for finding software, AI/ML and data internships and entry-level jobs in India, including remote roles open to applicants in India.

**Project status** · Planning. The first GitHub checkpoint contains the roadmap and source-code inventory. Phase 1 will deliver a local inbox that can import a posting, shortlist it and track an application.

## What the app will do

1. **Find jobs.** Bring direct employer postings and optional job-board saved searches into one inbox. Keep the original link, flag likely duplicates and show when each source was last checked.
2. **Send timely alerts.** Run a quiet Windows background worker and send matching jobs to your phone through ntfy. The local worker checks sources while your PC is awake and online.
3. **Explain fit and prepare applications.** Use a local Ollama model to compare a posting against your CV and produce drafts you can inspect, edit and export.
4. **Track outcomes.** Keep deadlines, assessments, interviews and follow-ups in one application timeline. You review and submit each application.

## How it will be built

The app will use Python collectors, SQLite and a dashboard served on localhost. Fast job checks and notifications will run independently of the local model. Optional connections to job boards or email will depend on the account and source you choose. CVs, profile facts and application history will be stored locally by default.

The [build tracker](tracker.md) defines the phases, exit checks and exact integration points for JobOps, Career Ops, Scout Engine, India Tech Internships Tracker and the original Windows monitor. It records which code can be adapted, which interfaces to call and which behaviors to use as design references.

## Development workflow

- Add unit tests while implementing each feature. Use fixtures for source payloads, deduplication, stage changes and retry behavior.
- Run the feature tests and relevant regression checks before committing. Add integration and end-to-end checks when a feature crosses a database, API, Windows task or notification boundary.
- Commit each verified feature. Push the tested commits to GitHub after the phase exit checks pass.
- Record verification results and any device or account checks still pending in the tracker.
