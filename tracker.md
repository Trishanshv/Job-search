# Job search workspace build tracker

Last reviewed 22 December 2026 (IST) · **Baseline collected · U1 correctness checks passed**

The [December comparison](#december-comparison-and-release-criteria) records the measured gaps and the implementation decisions for this update.

## Goal

Build one local Windows app for finding, evaluating and tracking internships and entry-level software, AI/ML and data jobs in India, including remote roles open to applicants in India. The daily workflow is **Find → shortlist → check fit → prepare → apply → track**. A strong new match should reach the phone with the application link while the PC is awake. Application materials and profile facts stay on this PC by default.

## What the finished app looks like

- **Job inbox.** See new roles, confirmed duplicates, deadlines and why a role matched. Open the employer's posting and check the source for salary, eligibility or internship-to-full-time conversion when the employer publishes it. Unclear facts stay labelled as unknown.
- **Phone alerts.** Tap a strong-match notification to open the posting. The local worker runs quietly in the background while the laptop is awake. The source health view shows which feeds ran and when.
- **Application workspace.** Open a job to get an Ollama-powered fit brief against your CV, identify gaps and generate a tailored CV or answers for review. Save the final package against the job. You submit the application.
- **Application tracker.** See saved jobs, submissions, assessments, interviews, offers and follow-ups in one timeline. A posting can expire while its application and notes remain available.

The initial release prioritizes the inbox, alerts and application timeline. Local AI drafts and deeper source discovery ship as their evaluation phases pass.

## Integration decisions

| Project | Feature to bring into the combined app | Integration |
| --- | --- | --- |
| JobOps | Multi-board discovery, a saved jobs inbox, application stages and email-assisted tracking | Build the shared inbox and pipeline in the new app. Trial a read-only import through the existing local JobOps API after testing authentication and response shapes on version 0.14.0. Map imported records to the same job and application IDs. The checkout has AGPL-3.0 plus the Commons Clause. Review the license before embedding or distributing any of its code. [JobOps license](https://github.com/DaKheera47/job-ops/blob/main/LICENSE) |
| Career Ops | Fit reports, CV tailoring, recruiter drafts, interview prep and follow-ups | Start with its local Ollama evaluation workflow as a reference. Reuse narrowly scoped MIT-licensed components where their inputs and outputs fit. Preserve required notices. Keep the user's profile and the application timeline in the combined app. [Standalone scripts](https://github.com/career-ops-hq/career-ops/blob/main/docs/SCRIPTS.md) · [Career Ops license](https://github.com/career-ops-hq/career-ops/blob/main/LICENSE) |
| India Tech Internships Tracker | Direct employer sourcing, India-specific internship filters and per-company health | Implement the workflow against employer feeds. The installed license reserves rights to the code and data, so the new project's baseline uses independent sources. Revisit a direct integration if the maintainer grants permission. [Internship Tracker license](https://github.com/Sarthzk/internship-tracker/blob/main/LICENSE) |
| Scout Engine | Employer discovery, evidence attached to listing fields, duplicate suggestions and safe expiration | Reuse selected MIT-licensed Python components with attribution. Map them into our SQLite model and run eligible sources through the same local worker. [Pinned Scout Engine source](https://github.com/rahulsiiitm/scout-engine/tree/05ea8f8640f132e4f38dfb172a5ba56b556f6992) · [MIT license](https://github.com/rahulsiiitm/scout-engine/blob/05ea8f8640f132e4f38dfb172a5ba56b556f6992/LICENSE) |
| Personal Job Monitor prototype | Existing ATS integrations, URL deduplication, five-minute polling and ntfy delivery | Reuse the monitor code where it fits. Migrate eligible bookmarks, settings or delivery history by provenance and verify the import with a dry run. Keep the prototype task disabled during development. |

**Proposed stack.** Keep the working Python collectors and SQLite. Put a small loopback web app on top with one local database, one dashboard and one background worker. Build the first release with a lightweight Python web framework and server-rendered pages. Store live data, logs and exports under a local app-data directory. Keep each upstream checkout separate and pin the versions used for any adapter.

**Data flow.** Employer feeds, authorized APIs, saved searches and pasted job links → normalize and record provenance → merge clear duplicates → apply basic eligibility rules → queue immediate alerts and optional model analysis → review the shortlist → prepare application materials → track status and outcomes.

### Scout Engine evaluation

**Decision.** Adopt selected modules. The best returns are in finding employer sites our current adapters miss and showing where claims came from. Scout Engine's checked-in 6 December scan reported 163 successful sources out of 167 attempted. That shows it has exercised a substantial registry. Its value for this app depends on how many fresh, relevant India or India-remote roles those sources add after deduplication. [Checked-in scan stats](https://github.com/rahulsiiitm/scout-engine/blob/05ea8f8640f132e4f38dfb172a5ba56b556f6992/data/scan-stats.json)

| Take into the build | Verification before enabling it |
| --- | --- |
| ATS detection, JobPosting JSON-LD extraction and bounded public career-page discovery | Start with a small employer sample. Compare unique relevant results against the direct-feed baseline and record source health and runtime. |
| SmartRecruiters and Personio adapters, with Workable after a fix | Verify real postings and local fixtures per connector. A mocked Workable fetch on a non-remote posting reproduced an undefined `lower` variable in the reviewed checkout. |
| Field-level provenance for deadlines, eligibility, compensation and internship conversion | Verify each displayed claim against employer-provided data. Keep missing salary and conversion evidence as unknown. |
| Exact duplicate matching, near-duplicate suggestions and closure after two complete successful misses | Verify distinct postings survive similarity matching, failed or partial scans cannot close jobs, and expired listings retain their application histories. |

The friend's daily GitHub Issues workflow and profile-specific salary and graduation-year gates belong to his setup. Our local workflow keeps salary disclosure optional, records each user's own eligibility preferences and gives direct feeds their own polling schedule. The combined app's saved searches remain the route to major job-board coverage.

Six targeted upstream tests passed in the local checkout, covering deduplication, JSON-LD and delegated closure evidence. This was a source review with fixture tests. The proposed integrations are scheduled in the phases below.

## Plan re-check

The [upstream audit and implementation plan](docs/upstream-audit.md) records the 11 December comparison and confirmed bugs. The [phased upgrade plan](#next-update--upstream-upgrade-plan) below tracks implementation order, dependencies and exit checks.

- **Build the daily workflow before widening coverage.** Phase 1 uses a pasted listing and one employer feed to prove intake, deduplication, shortlisting and application history. Phase 2 adds core sources. JobOps, mailbox integration and broader Scout crawling can follow the first quiet alert test if account setup or live-source verification takes longer.
- **Keep one app in charge of state.** SQLite owns postings, source observations, alert delivery and application history. A source reports facts about a posting. User actions record application stages. Model analysis and mailbox signals produce suggestions. This also keeps the app usable when JobOps, Gmail or Ollama is unavailable.
- **Separate discovery from alerting and model work.** Connectors return postings plus fetch status and whether the result is complete or partial. Persist observations and the notification queue before calling ntfy. Fast alerts use deterministic eligibility. Model calls run separately and can be benchmarked once intake and a minimal profile are available.
- **Make optional work earn its place.** Compare JobOps and the extra Scout adapters against the same direct-feed baseline over the same period. Track unique relevant leads, incorrect matches and source reliability. Prefer deterministic evidence extraction where it gives the same result as the model.

## Code marked for the build

Upstream links point to the reviewed revisions. Prototype paths refer to the separate local checkout. The symbol and approximate line identify the block to start from. **Adapt** is code selected for reuse, with focused tests before wiring it in. **API** is an external interface to call if the integration proves useful. **Reference** is a behavior or design to implement independently. **Trial** is a candidate pending the stated check.

### Personal Job Monitor — current working baseline

| Phase | Marked block | Use |
| --- | --- | --- |
| 1–2 | `job-monitor/monitor.py` · `Job` (56), `board_jobs` (93), `job_key` (207), `classify` (225). `job-monitor/settings.json` · search defaults and board registry | **Adapt.** Keep direct Greenhouse, Lever and Ashby parsing and the starting role/location rules. Preserve ATS-specific posting IDs and meaningful query parameters. Add a source result contract and distinguish confirmed India eligibility from eligibility that needs review. |
| 1–2 | `job-monitor/monitor.py` · `SCHEMA` (248), `record` (267), `run` (367) | **Adapt.** Keep transactional ingestion and per-source error reporting. Extract storage and scheduling boundaries. Replace the blanket clearing of active sightings at the start of `record` with explicit closure handling for verified complete results. |
| 2 | `job-monitor/monitor.py` · `fresherflow_jobs` (133), `himalayas_jobs` (145), `mailbox_jobs` (168) | **Trial.** Validate feed terms, freshness and usefulness. The Gmail prototype reads message headers and queues a generic alert. A future job-level importer needs authorized access to message content and posting-link extraction. Keep the Internship Tracker feed out of the new code path unless permission is granted. |
| 3 | `job-monitor/monitor.py` · `publish` (295), `deliver` (311), worker lock in `main` (401). `job-monitor/Setup.ps1` · scheduled task action | **Adapt** ntfy publishing, retry state and single-instance behavior. **Reference** the task settings while replacing the PowerShell console action with a windowless launcher. Verify phone delivery after subscription. |

### JobOps — installed revision `7fac74f`

| Phase | Marked block | Use |
| --- | --- | --- |
| 2 | [Jobs read routes](https://github.com/DaKheera47/job-ops/blob/7fac74fc709aa64ba7b590042757101e39c5ec60/orchestrator/src/server/api/routes/jobs/read.ts#L40) · list (40), detail (173). [Query schema](https://github.com/DaKheera47/job-ops/blob/7fac74fc709aa64ba7b590042757101e39c5ec60/orchestrator/src/server/api/routes/jobs/shared.ts#L223) · `listJobsQuerySchema`. [JobListItem](https://github.com/DaKheera47/job-ops/blob/7fac74fc709aa64ba7b590042757101e39c5ec60/shared/src/types/jobs.ts#L256) | **API.** Trial authenticated `GET /api/jobs?view=list` and request individual details only as needed. Map source IDs, URLs, titles, timestamps and evidence into our schema. The route returns a whole list and revision, so measure response size and repeated imports. Account setup and live API behavior still need verification. |
| 2 | [discover-jobs.ts](https://github.com/DaKheera47/job-ops/blob/7fac74fc709aa64ba7b590042757101e39c5ec60/orchestrator/src/server/pipeline/steps/discover-jobs.ts#L159) · `discoverJobsStep`. [import-jobs.ts](https://github.com/DaKheera47/job-ops/blob/7fac74fc709aa64ba7b590042757101e39c5ec60/orchestrator/src/server/pipeline/steps/import-jobs.ts#L7) · `importJobsStep`. [Working Nomads runner](https://github.com/DaKheera47/job-ops/blob/7fac74fc709aa64ba7b590042757101e39c5ec60/extractors/workingnomads/src/run.ts#L598) · `runWorkingNomads` | **Reference.** Use these to understand how an extractor becomes a stored JobOps result and to evaluate Working Nomads as optional coverage. Call the installed instance's supported output interface for any import. |
| 1, 5 | [Stage history](https://github.com/DaKheera47/job-ops/blob/7fac74fc709aa64ba7b590042757101e39c5ec60/shared/src/stage-history.ts#L30) · `getEffectiveStageHistory`. [Stage routes](https://github.com/DaKheera47/job-ops/blob/7fac74fc709aa64ba7b590042757101e39c5ec60/orchestrator/src/server/api/routes/jobs/stages.ts#L46). [Email review inbox](https://github.com/DaKheera47/job-ops/blob/7fac74fc709aa64ba7b590042757101e39c5ec60/orchestrator/src/server/api/routes/post-application-review.ts#L59) | **Reference.** Independent application event history and a review queue for email suggestions. Start with local manual stages. Any JobOps stage migration or email sync needs its own verification and scope. |

### Career Ops — installed revision `9170fed`

| Phase | Marked block | Use |
| --- | --- | --- |
| 4 | [ollama-eval.mjs](https://github.com/career-ops-hq/career-ops/blob/9170fed51af6894753a9f520074529d15e38a004/ollama-eval.mjs#L327) · connection settings (126), loopback check (212), Ollama chat request (327). [Fit evaluation](https://github.com/career-ops-hq/career-ops/blob/9170fed51af6894753a9f520074529d15e38a004/modes/oferta.md#L183) · CV match (183), gaps (272), level (282) | **Adapt** the local request and fit rubric. The CLI builds markdown from a larger profile and report workflow. Use a narrower prompt and a schema-validated JSON result. Write results to the combined app's own storage. |
| 5 | [CV payload schema](https://github.com/career-ops-hq/career-ops/blob/9170fed51af6894753a9f520074529d15e38a004/lib/cv-payload-schema.mjs#L197) · `validatePayload`. [Fact verification](https://github.com/career-ops-hq/career-ops/blob/9170fed51af6894753a9f520074529d15e38a004/verify-cv-facts.mjs#L3154) · `verifyFacts`. [HTML builder](https://github.com/career-ops-hq/career-ops/blob/9170fed51af6894753a9f520074529d15e38a004/build-cv-html.mjs) | **Adapt** payload validation and evaluate the fact checks against supported and fabricated claims. **Trial** the renderer behind a local export interface with a fixed test profile, then verify the PDF output. |
| 5 | [Application answers](https://github.com/career-ops-hq/career-ops/blob/9170fed51af6894753a9f520074529d15e38a004/modes/oferta.md#L780) · Block H. [Email draft](https://github.com/career-ops-hq/career-ops/blob/9170fed51af6894753a9f520074529d15e38a004/modes/email.md#L171) · fit points and draft structure. [Interview prep](https://github.com/career-ops-hq/career-ops/blob/9170fed51af6894753a9f520074529d15e38a004/modes/interview-prep.md#L170) · round breakdown. [Follow-up cadence](https://github.com/career-ops-hq/career-ops/blob/9170fed51af6894753a9f520074529d15e38a004/followup-cadence.mjs#L851) · `computeNextFollowupDate` | **Adapt** the draft formats and due-date calculation. Keep review, submission and local application events in the dashboard. |

### India Tech Internships Tracker — installed revision `41edd52`

| Phase | Marked block | Use |
| --- | --- | --- |
| 1–2 | [Filters](https://github.com/Sarthzk/internship-tracker/blob/41edd527a1e188cb220834a079f80b2c854912f3/tracker/filters.py#L254) · `is_india_location` (254), `is_internship` (258), `keep` (297). [Models](https://github.com/Sarthzk/internship-tracker/blob/41edd527a1e188cb220834a079f80b2c854912f3/tracker/models.py#L162) · `RawPosting` (162), `Listing` (187) | **Reference.** Compare how internship scope, normalized locations and descriptions feed classification. Implement the agreed India and remote eligibility behavior against independent employer data and our own fixtures. |
| 2 | [Fetch and normalization flow](https://github.com/Sarthzk/internship-tracker/blob/41edd527a1e188cb220834a079f80b2c854912f3/tracker/main.py#L82) · `fetch_company` and `build_listings`. [Workday facets](https://github.com/Sarthzk/internship-tracker/blob/41edd527a1e188cb220834a079f80b2c854912f3/tracker/fetchers/workday.py#L64) · `find_india_facets` | **Reference.** Workday and Eightfold are candidates if Phase 2 shows important employers are missing. Confirm a supported employer data route and use independent implementations. |
| 2–3 | [Listing diff](https://github.com/Sarthzk/internship-tracker/blob/41edd527a1e188cb220834a079f80b2c854912f3/tracker/diff.py#L34) · `merge`. [Health](https://github.com/Sarthzk/internship-tracker/blob/41edd527a1e188cb220834a079f80b2c854912f3/tracker/health.py#L22) · `is_suspicious_drop` (22), `record_fetch` (36). [Alerts](https://github.com/Sarthzk/internship-tracker/blob/41edd527a1e188cb220834a079f80b2c854912f3/tracker/notify.py#L125) · `plan_alerts` (125), `deliver` (161) | **Reference.** Use the design ideas of counting reliable observations, surfacing abnormal source drops and recording delivery success. The repository license does not grant code or data reuse, so these blocks stay reference-only. |

### Scout Engine — reviewed revision `05ea8f8`

| Phase | Marked block | Use |
| --- | --- | --- |
| 2 | [ATS fingerprinting](https://github.com/rahulsiiitm/scout-engine/blob/05ea8f8640f132e4f38dfb172a5ba56b556f6992/src/scout_engine/discovery/ats_fingerprint.py#L14) · `fingerprint_ats_url` and `fingerprint_ats_links`. [JSON-LD](https://github.com/rahulsiiitm/scout-engine/blob/05ea8f8640f132e4f38dfb172a5ba56b556f6992/src/scout_engine/crawl/jsonld.py#L85) · `opportunities_from_jsonld`. [Career page adapter](https://github.com/rahulsiiitm/scout-engine/blob/05ea8f8640f132e4f38dfb172a5ba56b556f6992/src/scout_engine/sources/career_page.py#L280) · `CareerPageAdapter.fetch` | **Adapt** ATS detection and JSON-LD parsing. **Trial** the bounded career-page adapter with its robots policy, safe fetching and source attribution intact. Start with explicit employers and record what the fallback adds. |
| 2 | [SmartRecruiters](https://github.com/rahulsiiitm/scout-engine/blob/05ea8f8640f132e4f38dfb172a5ba56b556f6992/src/scout_engine/sources/smartrecruiters.py#L46) · `fetch`. [Personio](https://github.com/rahulsiiitm/scout-engine/blob/05ea8f8640f132e4f38dfb172a5ba56b556f6992/src/scout_engine/sources/personio.py#L18) · `parse_positions` and adapter. [Workable](https://github.com/rahulsiiitm/scout-engine/blob/05ea8f8640f132e4f38dfb172a5ba56b556f6992/src/scout_engine/sources/workable.py#L26) · `fetch` | **Trial.** Test all pages, provider limits, missing required data and live sample coverage. Fix Workable's undefined `lower` first. Treat capped results, including capped SmartRecruiters detail collection, as partial for closure purposes. |
| 2 | [Deduplication](https://github.com/rahulsiiitm/scout-engine/blob/05ea8f8640f132e4f38dfb172a5ba56b556f6992/src/scout_engine/dedupe.py#L39) · `duplicate_similarity` and `find_duplicate`. [Closure and rediscovery](https://github.com/rahulsiiitm/scout-engine/blob/05ea8f8640f132e4f38dfb172a5ba56b556f6992/src/scout_engine/runner.py#L141) · `_closure_evidence_keys` (141), `_preserve_rediscovered_lifecycle` (158), `_mark_source_disappearances` (194) | **Adapt** scoring for duplicate suggestions and absence semantics. Keep the prototype's more specific URL keys. A local fixture confirmed Scout's canonicalizer collapses different `jobId` query values. Empty, failed, bounded or incomplete scans require separate handling, and a temporary closure must leave application history intact. |
| 4–5 | [Eligibility](https://github.com/rahulsiiitm/scout-engine/blob/05ea8f8640f132e4f38dfb172a5ba56b556f6992/src/scout_engine/enrich/eligibility.py#L24) · experience and graduation extraction. [Conversion](https://github.com/rahulsiiitm/scout-engine/blob/05ea8f8640f132e4f38dfb172a5ba56b556f6992/src/scout_engine/enrich/conversion.py#L27) · `detect_conversion_signal`. [Email signals](https://github.com/rahulsiiitm/scout-engine/blob/05ea8f8640f132e4f38dfb172a5ba56b556f6992/src/scout_engine/email_signals.py#L35) · `propose_stage` | **Adapt** deterministic evidence extraction while retaining source text for verification. **Trial** stage suggestions against matched job IDs and sample replies. Keep Scout's personal salary and graduation policies out of the default profile. |

**Regression fixtures to carry forward.** Scout's [JSON-LD](https://github.com/rahulsiiitm/scout-engine/blob/05ea8f8640f132e4f38dfb172a5ba56b556f6992/tests/test_jsonld.py#L5), [deduplication](https://github.com/rahulsiiitm/scout-engine/blob/05ea8f8640f132e4f38dfb172a5ba56b556f6992/tests/test_dedupe.py#L9) and [delegated closure](https://github.com/rahulsiiitm/scout-engine/blob/05ea8f8640f132e4f38dfb172a5ba56b556f6992/tests/test_delegated_closure_evidence.py#L31) tests passed on re-run. Pair these with fixtures for distinct query-based IDs, same title at different locations, partial pagination, repeated import, a temporary source failure and a failed push followed by retry.

## Development and GitHub checkpoints

- Add or update unit tests while implementing each feature. Use offline fixtures for posting payloads, eligibility, posting IDs, application transitions and retry behavior.
- Run the feature tests and the relevant regression suite before committing. Add integration tests at component boundaries, including SQLite migrations and transaction recovery, feed parsing, localhost API endpoints and the alert outbox.
- Run end-to-end and platform checks as each phase requires them. Verify actual Windows task behavior and phone receipt in Phase 3. Use model benchmarks and an offline fallback check in Phase 4. Record any check that needs a real account, device or live source.
- Commit each completed feature only after its applicable checks pass. Record the commit or test evidence in the phase. Push the tested commits to GitHub when the phase exit checks pass. If a check fails, fix it and rerun the affected suite before progressing.
- The initial GitHub checkpoint publishes the README and this tracker. Its checks cover document links, the roadmap and the staged file list. Application tests start with the first implementation feature.

## Phases

| Phase | Deliverable | Status |
| --- | --- | --- |
| 0 | Stop the prototype and record the build plan | Done |
| 1 | A local app that can import, shortlist and track a posting | Done |
| 2 | Direct employer discovery and assisted intake | Done |
| 3 | Silent Windows monitoring and phone alerts | Done |
| 4 | Local model for fit analysis and ranking | Qwen verified · Llama comparison pending |
| 5 | Application preparation and follow-up workflow | Core exit check passed |
| 6 | Measured pilot and daily-use release | Observation ended 17 December. User effort and coverage review still open. |
| 7 | Optional off-PC monitoring | Later |

### Phase 0 — Stop the prototype

- [x] Disable the **Personal Job Monitor** scheduled task and stop any active task instance.
- [x] Verify Task Scheduler reports **Disabled** and that no matching monitor process is running.
- [x] Inspect source licenses, repo integration points and laptop hardware.
- [x] Record phase order, dependencies and acceptance checks in this tracker.

### Phase 1 — Core app and one complete workflow

- [x] Establish the local app-data directory, versioned SQLite schema, explicit launch and shutdown, and the localhost dashboard.
- [x] Store postings, source identities, preferences and application stage events. Keep employer-posted time, first-seen time, last-seen time and deadline distinct.
- [x] Save editable role, location and experience preferences with India and remote-eligible defaults. Matching, explicit job-type filters and ambiguous eligibility review are Phase 2 work.
- [x] Implement manual URL or description intake, shortlist, archive and status changes. Import public Greenhouse boards and link to employer postings where a link is available.
- [x] Implement repeatable imports, backup and restore. Keep prior URLs linked to the same opportunity when an employer updates the URL.

**Verification.** All 31 automated tests passed with the Edge smoke test enabled. The browser run recorded Saved, Applied and Interview, saved a live SQLite backup, restored it into a new database and reopened the interview history. Unit and integration tests cover repeated and concurrent imports, distinct job IDs, an employer URL change, archive and atomic import failure. A live Greenhouse check normalized 44 Sigmoid postings. The review also reproduced and fixed a Chromium form-submission error.

Phase 2 adds saved searches and source-run records. The durable notification queue belongs to Phase 3. Fit evaluations and CV facts belong to Phases 4 and 5. The prototype scheduled task is disabled.

### Phase 2 — Broaden discovery and verify freshness

- [x] Port Greenhouse, Lever and Ashby public connectors and seed a starter registry that accepts additional boards. Live Greenhouse and Lever scans passed. Ashby fixtures passed, and Ashby's live API returned HTTP 403 from this host.
- [x] Save searches, job-type filters and source-run status. Apply rule-based profile matching with a **Review** label for uncertain eligibility, conflicting remote restrictions and ambiguous experience.
- [x] Use Scout-style detection for pasted links to supported ATS hosts. Preserve positive sightings and distinguish missing postings from failures or incomplete scans.
- [x] Merge exact provider IDs and canonical URLs, keep uncertain duplicates visible as suggestions, and retain original source links.
- [x] Require two complete misses per known source before inferring closure. Reopen a reappearing posting without changing its application stage or history.
- [x] Add links to native searches on LinkedIn, Indeed, Naukri and Wellfound and direct searches on niche boards. Manual intake is available for leads from these sites.

- [x] Validate SmartRecruiters, Personio and Workable against representative employers. Add a pasted JobPosting JSON-LD path for independently sourced employer postings. Treat Workable as sightings-only, including when it repeats a listing across locations.
- [x] Apply Himalayas' attribution, original link and expiry conditions to a live preview. Keep FresherFlow as an external source because its repository has no detected reuse license. [Himalayas API](https://himalayas.app/api) · [FresherFlow](https://github.com/FresherFlow/India-Jobs-Internships)
- [x] Add assisted imports for the installed JobOps response shape and saved-search email links. Both use user-supplied data. A live authenticated JobOps import and automatic mailbox intake still depend on account access.

**Verification.** A live scan stored 44 Sigmoid Greenhouse and 42 Hevo Data Lever postings in one temporary workspace. Later live probes returned 9 Bolna Ashby, 111 Freshworks SmartRecruiters, 7 Cuculus Personio, and 23 combined Richpanel and BestEx Workable listings. The latter sources included India internships. An independent Edge workflow exercised source setup, saved filters, closure, reopening and application history. Automated fixtures cover assisted import and cross-post history preservation. The Himalayas preview returned 20 current rows in the live check.

### Phase 3 — Quiet background runs and phone alerts

- [x] Ship a direct `pythonw.exe` Task Scheduler action with a project working directory and per-database process lock. Provide pause and manual checks in the dashboard.
- [x] Check sources on configurable intervals with a SmartRecruiters minimum and backoff after failures. Record source health, worker runs and notification attempts. Keep uncertain matches visible in the inbox's **Review** filter. A digest remains optional.
- [x] Persist matching new postings in an ntfy outbox with quiet per-source baselines, cross-post deduplication, retry and expiry. Send the posting link and omit CV content, job descriptions and email metadata.
- [x] Verify three automatic Windows task ticks on an isolated workspace using the GUI-subsystem executable. Confirm the replacement task's live baseline succeeded and the prototype stayed disabled. Simulated failure and recovery verified in tests. Physical sleep/resume remains a pilot check.
- [x] Confirm handset receipt and application-link opening after installing ntfy and subscribing.

**Verification.** All 80 tests passed with Edge enabled, including queue, backoff and restart behavior. The bug-review agent verified the monitor UI in Edge and the Windows GUI-subsystem executable. The replacement's first live worker invocation checked 12 due boards with no fetch failures. The user confirmed that a fresh ntfy notification arrived on Android and that tapping it opened the employer posting.

### Phase 4 — Benchmark and add a local model

The laptop has an RTX 4050 with **6,141 MiB VRAM**, **15.7 GiB RAM** and an i5-13500HX. Start by comparing **Llama 3.2 3B** and **Qwen3 4B** through Ollama on Windows. Their listed packages are about 2.0 GB and 2.5 GB. Runtime memory also depends on context length and GPU offload. Use a modest context initially and measure it on this machine before choosing or downloading a larger model. [Ollama for Windows](https://docs.ollama.com/windows) · [Llama 3.2](https://ollama.com/library/llama3.2) · [Qwen3](https://ollama.com/library/qwen3)

- [x] Verify the official Windows Ollama archive and start a cloud-disabled, loopback-only service. Run Qwen3 4B with GPU offload on the labelled 32-posting sample. Ollama reports **100% GPU** and a 4,096-token context on the RTX 4050.
- [ ] Run Llama 3.2 3B against the same sample. Repeated model weight transfers failed with timeouts or EOF. Llama has not run locally, so its GPU use and quality remain unverified.
- [x] Extract eligibility, experience, skills, location and deadlines. Display snippets from the original posting and profile facts. Render `unknown` when evidence cannot be grounded. [Ollama structured outputs](https://docs.ollama.com/capabilities/structured-outputs)
- [x] Measure the rules baseline and profile reranking for Qwen. The rules surfaced 9 of 10 labelled eligible roles with **Review** included. The first 10 ranked results included 7 eligible roles after profile reranking, up from 6 with rules alone.
- [x] Store user overrides and cached reports tied to the current posting, local profile, model digest and report version. Re-evaluate on demand and discard stale results.
- [x] Run analysis in a separate background worker. Verify discovery and push delivery still work when Ollama is offline. Treat model outputs as reviewable evidence.

**Verification.** All 97 automated tests passed with Edge enabled. Live Qwen returned 31 schema-valid reports out of 32 requests, including one cold-start timeout. It matched 35 of 37 expected evidence fields. Median latency was 9.42 seconds and P90 was 12.81 seconds. Ollama reported roughly 3,033 MiB of model VRAM, and a separate live fit run reported 100% GPU. The app also handled a missing model against the live local service. Benchmark results describe one labelled sample with a sample profile.

**Exit check.** Qwen meets the initial targets and is the working default. The comparison with the smaller Llama model remains open. A live comparison needs the Llama weights to download successfully.

### Phase 5 — Prepare applications and track outcomes

- [x] Create a local profile of verified CV facts, projects, skills and examples. Attach generated claims to profile facts and show changes side by side before export.
- [x] Add a fit brief, tailored CV export, application answers, recruiter message drafts and interview questions tied to the actual posting. Generate only after the user requests a draft. The user reviews materials, submits applications and sends messages.
- [x] Track **Saved → Preparing → Applied → Assessment → Interview → Offer / Rejected / Withdrawn**. Add a deadline view, follow-up dates, notes and outcome history. Keep each draft and export tied to the posting and CV revision.
- [ ] Optionally match application emails to open records and suggest stage changes. Review uncertain matches before changing the timeline. Keep this mailbox workflow separate from saved-search intake.

**Exit check passed.** On a live Hevo Data internship posting, a test profile used the local Qwen fit report to prepare and review an application draft, export Markdown and CV text, record Applied manually and add a follow-up in a temporary workspace. Tests verify exact CV evidence, preservation of the original, draft history and reviewed-only export.

### Phase 6 — Pilot and release

- [x] Start the pilot in the live workspace. Add measurement tools to the dashboard and CLI. Verify time boundaries, source attribution, delivery acknowledgment, sample entry and mobile layout.
- [x] Collect seven days of automatic source and ntfy observations. Manual coverage and preparation time still need samples.
- [ ] Compare the pilot against the prototype's direct-feed coverage and the existing manual workflow. Keep sources and AI steps that save measurable effort or improve coverage.
- [x] Verify repeat installation, quiet task execution, post-reboot operation, backup and restore, and pause and uninstall controls. Document model setup and phone and desktop subscriptions.
- [ ] Observe recovery after a real sleep/resume interval and review the live alert and effort samples.
- [ ] Ship once the core workflow works from an empty profile to application tracking and the pilot meets the agreed alert and effort targets.

**Observation window.** 10 December 2026 at 2:20 pm through 17 December 2026 at 2:20 pm IST. The live monitor supplies board results and delivery acknowledgments. Device duplicates, independently checked coverage and workflow time come from manual samples in **Monitor → Seven-day pilot**.

**Prototype comparison.** The old configuration included 21 employer boards and three other feeds. The new configuration has 13 employer boards, including nine shared with the prototype and four new boards. The prototype's last recorded run had errors on all 24 entries. The new monitor showed 11 complete and two partial latest scans at pilot setup. Lead yield still needs a review across comparable observation windows.

**Windows verification.** Two installs under the same test task name produced one action targeting `pythonw.exe`. The paused test task ran successfully and was then removed. The existing production task resumed after the last Windows reboot. A snapshot restored into a separate file with SQLite integrity and foreign-key checks passing, preserving 503 saved listings and 2,507 scan runs at the time of backup.

**Exit check.** Daily use takes one dashboard and one phone channel. Setup can be repeated on the same machine without duplicate tasks, loss of history or visible console windows.

### Phase 7 — Optional monitoring when the laptop is off

- [ ] If needed after the pilot, deploy discovery and push delivery to an always-on host using only public or authorized posting data. Keep the private profile, resume files and local model on the laptop unless the user requests a different setup.
- [ ] Test a full laptop-off interval, source outages and handoff back to the local inbox. Assign each source to one active polling worker to avoid duplicate alerts.

**Exit check.** A seeded posting triggers an alert while the laptop is off and appears once in the dashboard when the laptop comes back online.

## December comparison and release criteria

### What the live monitor established

The baseline ran from 10 to 17 December 2026 at 14:20 IST on the Windows worker at [`ff94a37`](https://github.com/Trishanshv/Job-search/commit/ff94a3709b6ccc18f1a658c64cee1196665bafa5). It used schema 6, 13 starter boards, five-minute base polling, a 15-minute SmartRecruiters minimum and two years of target experience. Roles were software engineering, AI/ML and data, across India and remote roles open to India. The clock measures when a job reached the local worker and when ntfy acknowledged it. Publication delay, device arrival and time the PC spent asleep need separate measurements.

| Baseline signal | Observed value | How to interpret it |
| --- | --- | --- |
| Scan outcomes | 5,371 complete, 1,039 partial, 459 failed out of 6,869 | The two Workable feeds account for the 1,039 partial scans. Their public widgets can establish a sighting. They cannot establish that a role disappeared. Investigate repeated failures by source and measure scan gaps separately from parser errors. |
| New canonical records | 54 across the 13 boards | Freshworks supplied 22, Razorpay 14, Perplexity 4, CRED and Cuculus 3 each, Bolna and Zeta 2 each, and four boards one each. This counts first discovery. A second board carrying the same job receives no credit in this baseline. |
| Immediate rule matches | 1 of 54, from Bolna | Inspect Review and excluded rows to find missing evidence. Increasing the total number of alerts alone could lower quality. Establish recall with a separately reviewed sample. |
| Delivery | 1 ntfy acknowledgment, 1 second after discovery | This single observation establishes that the queue ran. It cannot establish typical handset delay, tail latency or reliability under load. |
| Human checks | 0 coverage samples, 0 manual sessions, 0 app sessions, 0 duplicate reports | Coverage, time savings and the true duplicate rate are unmeasured. Keep these fields explicitly unmeasured until reviewed. |

### Where each upstream project leads

Compared the installed code paths in the [detailed audit](docs/upstream-audit.md) with the upstream README revisions below on 22 December. Counts reported by the projects cover different regions, categories and observation windows. Evaluate all four on the user's India and early-career scope before drawing conclusions about leads per day.

| Project and evidence | Advantage and local gap | Implementation and proof required |
| --- | --- | --- |
| [JobOps `606062d`](https://github.com/DaKheera47/job-ops/tree/606062d54b736fbe4e7c4043143d7bf25201744b) | Multi-board search, profile scoring, tailored documents and Gmail-based stage updates. The baseline accepts pasted API exports and saved-search links. Discovery stops at the imported snapshot and replies require manual stage entry. | Use its supported list and revision endpoints from a loopback-only bridge. Preserve source ID, canonical employer link, import revision, local stage and notes on replay. Keep a failed sync visible and retryable. Route reply proposals to review with enough evidence to tell two applications at one company apart. Prove idempotence and stage ordering with duplicate and delayed messages. |
| [India Tech Internships Tracker `79cc9b1`](https://github.com/Sarthzk/internship-tracker/tree/79cc9b1af8c7afd904718ac08a77306c230b15a3) | The 22 December README reports 190+ companies and 66 open internships at 30 companies. Its direct employer mix includes providers our six baseline adapters miss. Hosted runs also cover laptop downtime. Its inventory includes disciplines outside this search. | Independently verify India employer feeds and maintain our own provider fixtures. Start with Workday and test a second India-relevant adapter. Check multi-location roles, duplicate pages, provider totals, explicit zero, unexplained drops and recovery. Promote sources on useful lead yield and reliability. The registry and listings remain governed by the upstream rights notice. |
| [Scout Engine `c08c07b`](https://github.com/rahulsiiitm/scout-engine/tree/c08c07bfedb6de555227fcefbedc4779a8e4c4f9) | About 150 boards, bounded career-page crawling, richer evidence for languages, work authorization and pay, and maintenance of long-closed jobs. The baseline requires a known board or pasted page source. | Support a curated employer URL, inspect its structured job data and approved detail links, and suggest a supported ATS where discovered. Apply robots and fetch budgets, keep provenance, and classify partial crawls as sightings. Measure actual additions outside the starter boards and inspect false closures during site changes. |
| [Career Ops `ed68713`](https://github.com/career-ops-hq/career-ops/tree/ed687135b872efa87d825c2d97ed3c9efb393825) | The current release advertises an opt-in shared map of 50,000+ companies, weighted evaluation, recruiter and cover letters, PDF export, interview stories, negotiation help and outcome patterns. The baseline selects exact CV text and supplies templates. A missed qualifier can change a claim's meaning. | Prioritize direct-employer discovery, traceable CV evidence, editable questions and answers, review-gated PDF export, interview practice and follow-up dates. Verify that a changed packet requires a fresh review and that PDF text can be extracted in order. Test map access and attribution before any opt-in integration. Compare 12 matched examples before claiming improved accuracy or speed. |

### How the upgrade will be judged

1. **Discovery.** Record the configured registry, number of sources actually contacted, scan completeness and overlap. Reconcile the union against official employer links and review independently found roles. Distinguish missing employers, stale links, unsupported locations, classifier errors and offline intervals. Credit both the first source and backup sources.
2. **Matching and speed.** Count reviewed positives, missed positives and unqualified pushes against the same labelled sample. Measure median and P90 discovery-to-acceptance latency with the sample size. Store separately reported phone and desktop receipt. Recheck retries, sleep and reconnect, expired deadlines and the quiet baseline. Require a single canonical queue entry for each newly eligible role.
3. **Application integrity.** A CV claim must retain employer, section, complete source text and qualifiers. Preserve the reviewed draft version and original CV. Compare the same posting and profile with and without generation. Record time, unsupported claims, missing answers and PDF extraction failures. Keep sending and submission under the applicant's control.
4. **Operations.** Rehearse a restore using a disposable copy of the live database. Check foreign keys, application/delivery history, and a real worker tick after deployment. Record which account integrations, external providers and always-on services are actually connected. An available adapter alone proves no production yield.

## Next update — Upstream upgrade plan

Added 11 December 2026 (IST). The goal is to find more verified India and India-remote internships and entry-level jobs, deliver accurate alerts, and shorten the path from shortlist to a reviewed application. This section tracks the update using U0 through U7. The [upstream audit](docs/upstream-audit.md) contains the pinned sources, reuse terms, file and function references, and comparison protocol.

| Update phase | Deliverable | Depends on | Status |
| --- | --- | --- | --- |
| U0 | Freeze the comparison baseline and prepare test data | Current Phase 6 pilot | Complete · automatic baseline only |
| U1 | Fix the seven verified bugs and rehearse the database migration | U0 fixture setup | All seven regression paths passed |
| U2 | Expand direct employer coverage and source evidence | U1 identity, eligibility and lifecycle fixes | Planned |
| U3 | Connect JobOps discovery and add recruitment reply review | U1 identity and history fixes | Planned |
| U4 | Build verified, editable CV and application packets | U1 CV context fix | Planned |
| U5 | Scale the inbox, improve pilot measurement and add regression checks | Start after U1. Integrate and verify against U2–U4. | Planned |
| U6 | Compare the upgrade, validate Windows rollout and release | U2–U5 and the frozen U0 pilot baseline | Planned |
| U7 | Trial monitoring while the PC is off | U6 evidence that downtime costs relevant leads | Optional |

### U0 — Establish the baseline

- [x] Save the elapsed report and a private backup outside the repository. Record the 13-board sample and missing denominators above.
- [x] Rehearse upgrade and restoration in a separate, paused database. Add a synthetic version 6 fixture with split Lever records, reviewed drafts, events, follow-ups and alerts.
- [x] Record the 115-test Edge-enabled audit baseline and reproduce each of the seven findings with isolated data.

**Exit check.** The baseline names the code revision, scope, measurements and denominators. The restored workspace and fixture preserve history and can be used to repeat the comparison. U1 fixture work can proceed while the current pilot collects results.

### U1 — Fix correctness before expanding coverage

| Order | Work and implementation files | Required regression |
| --- | --- | --- |
| 1 | Fix exact Lever hosted/apply aliasing and verify Ashby variants. Plan the observation and alias migration together in [models.py](job_search/models.py) `posting_key` and [db.py](job_search/db.py) `_save`/`posting_aliases`. [Issue #6](https://github.com/Trishanshv/Job-search/issues/6) | Same verified role retains its job ID and history through rescan. Distinct IDs remain distinct. Upgrading split records preserves stages, drafts, follow-ups and alert history. |
| 2 | Retain location evidence per source and resolve contradictory evidence in [db.py](job_search/db.py) `record_scan` and [matching.py](job_search/matching.py) `assess`. Add rules for explicit geography, required education and mandatory versus preferred experience. [Issues #2](https://github.com/Trishanshv/Job-search/issues/2) · [#7](https://github.com/Trishanshv/Job-search/issues/7) | Scan order gives the same outcome. Vague cross-posts preserve verified India evidence. Explicit exclusions stay out of alerts, and unclear evidence is visible in Review. |
| 3 | Re-evaluate recently discovered jobs when they first qualify and share deadline rules across [db.py](job_search/db.py), [monitor.py](job_search/monitor.py), [matching.py](job_search/matching.py) and [applications.py](job_search/applications.py) `upcoming`. [Issues #1](https://github.com/Trishanshv/Job-search/issues/1) · [#3](https://github.com/Trishanshv/Job-search/issues/3) | Review → Match queues exactly once. Historical baselines stay quiet, expired jobs stay out of alerts, and closed jobs leave the deadline view while user follow-ups remain. Date-only deadlines are inclusive in IST. |
| 4 | Distinguish confirmed-empty, partial, failed and abnormal-drop scans in [discovery.py](job_search/discovery.py) `Scan`/`fetch_source` and [db.py](job_search/db.py), then show the status in [views.py](job_search/views.py). [Issue #5](https://github.com/Trishanshv/Job-search/issues/5) | Verified repeated empty results can close stale jobs. Incomplete or suspicious results leave closure unconfirmed. A later sighting restores availability and preserves history. |
| 5 | Keep section, attribution and negation with selected CV lines in [applications.py](job_search/applications.py) `_select` and the normal create/review/export path. [Issue #4](https://github.com/Trishanshv/Job-search/issues/4) | Unpunctuated headings and wrapped lines preserve qualifying context or are omitted. The original CV and review history survive export. |

**Test suites.** [Store](tests/test_store.py) · [Source tracking](tests/test_source_tracking.py) · [Monitor](tests/test_monitor.py) · [Matching](tests/test_matching.py) · [Applications](tests/test_applications.py) · [Dashboard HTTP](tests/test_web.py).

**Verification.** 153 tests passed with Edge enabled. Schema 7 adds source-specific evidence, a 48-hour window for newly qualifying leads and ID signatures to check suspicious drops. Schema 8 consolidates exact official aliases, forwards retired job links and keeps a record of merged alerts. The migration fixture upgrades twice and verifies retained timelines, draft/export links and sent-versus-pending collisions. A paused copy of the original workspace also upgraded with integrity and foreign-key checks passing. The fixes are in [the U1 changes](https://github.com/Trishanshv/Job-search/compare/c613048...2bfaba3).

### U2 — Expand direct employer coverage

**First production cohort, 22 December 2026.** Expanded from 13 to 31 starter sources. [The registry](job_search/discovery.py) records every provider, token and employer. Six additions use Greenhouse and Lever. Nine [Keka](https://coditude.keka.com/careers) boards returned 295 listings with 16 rule matches in a point-in-time check. [Genpact Campus](https://genpact.wd108.myworkdayjobs.com/campussite) returned 97 listings over five Workday pages. Other Workday trials encountered throttling. Require a second reproducibly complete board before expanding that cohort. [employers.py](job_search/employers.py) bounds Workday to 240 listings and treats inconsistent totals or duplicate pages as partial.

[Predikt](https://predikt.in/careers/) returned nine listings and [KubeNine](https://careers.kubenine.com/) six, including an India software internship and a remote India DevOps internship. [career_pages.py](job_search/career_pages.py) follows robots rules and limits fetches to approved public sites. Results count as sightings. Never use an omission to close a job. First nonempty observations seed silently. Default minimum intervals are 30 minutes on career pages and Workday and 15 on Keka and SmartRecruiters. Other sources retain the configured cadence. Counts here describe listings at trial time. Only a later first sighting can demonstrate a genuinely new lead.

[Eligibility excerpts](job_search/matching.py) surface exact employer wording about graduation, experience, duration, conversion, pay and work authorization. No extra facts are inferred. The staged source build passed 212 tests with Edge. A restored copy of the pre-upgrade workspace migrated from schema 6 to 8 with 590 jobs and no integrity or foreign key errors.

- [ ] Trial Workday first on two or three independently verified employer boards with India openings. Add provider validation and source scheduling in [discovery.py](job_search/discovery.py), normalization near [coverage.py](job_search/coverage.py), and source status in [db.py](job_search/db.py) and [views.py](job_search/views.py). Use independent fixtures for pagination, mixed geography, duplicate IDs, explicit zero, throttling and partial responses.
- [ ] Rank Eightfold, Oracle HCM, Phenom, Darwinbox and Keka by incremental verified leads and source reliability. Promote candidates that add useful reach or fallback coverage in the trial. The India Tech Internships Tracker is a design reference for employer collection and health monitoring. Use independently identified employers, implementation and fixtures. [Internship Tracker reuse boundary](docs/upstream-audit.md#upstream-revisions-and-reuse)
- [x] Add curated public career roots using Scout’s ATS fingerprinting, then JobPosting JSON-LD and a bounded sitemap fallback. Reuse the normalized posting interface and retain source, observed time and evidence. Respect source rules and fetch limits. Use fallback results as sightings unless they meet the direct-feed completeness checks. Trial browser rendering only where earlier paths leave a documented coverage gap. [Scout adapter reference](docs/upstream-audit.md#2-expand-employer-coverage-and-provenance)
- [x] Extend [models.py](job_search/models.py), [matching.py](job_search/matching.py) and job detail with quoted evidence for graduation year, experience, internship length and conversion language. Keep uncertain eligibility visible for review.

**Exit check.** [Discovery](tests/test_discovery.py), [coverage](tests/test_coverage.py) and source lifecycle tests pass. A live trial records official URLs, source health and incremental eligible leads after deduplication. Enable only verified adapters on the default configuration.

### U3 — Connect JobOps and improve application tracking

- [ ] Verify the local JobOps service and its authenticated list/detail API against the installed version. Bound the response size and handle unavailable service, expired credentials and revised payloads. Keep pasted JSON as a usable import path. Extend [coverage.py](job_search/coverage.py) `jobops_rows` and the import route or CLI. Preserve upstream IDs and import provenance in [db.py](job_search/db.py). [JobOps API and license boundary](docs/upstream-audit.md#3-connect-jobops-and-improve-tracking)
- [ ] Compare JobOps aggregator leads with direct employer sources using the same filters and canonical identity. Keep local stages, evidence and alert state when a job is reimported. Aggregator omissions supply no closure evidence.
- [ ] Add a separate recruitment-reply review queue in [db.py](job_search/db.py), [web.py](job_search/web.py) and [views.py](job_search/views.py). Start with pasted or imported messages. Show candidate jobs and the proposed stage. Apply accepted changes through `set_stage` and keep the decision in history. Consider opt-in Gmail connection after the import workflow passes.

**Exit check.** Reimports stay idempotent and provider failures preserve existing records. Fixture and HTTP tests cover duplicate replies, two applications at one employer, ambiguous matches, and out-of-order events. Only a confirmed review changes the stage. Enable the bridge after the live API and an eligible lead sample are verified.

### U4 — Build a verified application packet

- [ ] Add structured CV entries with references back to verified source spans, original revision and employer/project. Use the Career Ops payload and fact checks as the adaptation points for claims and attribution. Update [applications.py](job_search/applications.py), [db.py](job_search/db.py), [fit.py](job_search/fit.py) and [fit_worker.py](job_search/fit_worker.py). [Career Ops reuse and renderer references](docs/upstream-audit.md#4-improve-the-application-packet)
- [ ] Add editable answers for user-provided questions, outreach drafts, interview prep and follow-up suggestions. Record edits as a new version or require renewed review before export. Keep the existing review, download and manual submission workflow in [web.py](job_search/web.py) and [views.py](job_search/views.py).
- [ ] Prototype one accessible, text-selectable ATS-friendly PDF layout after the validator passes. Retain text export and keep the verified manual workflow available when Ollama is offline. Verify the PDF's reading order, headings, line breaks and links with synthetic fixtures on Windows.

**Exit check.** Application and Edge tests cover CV → draft → edit → review → export and follow-up. A blind review of 12 paired example packets compares time to approval, answer coverage, extracted PDF text and claim attribution. Enable rewritten bullets by default only after the trial shows time saved and zero unsupported claims in the reviewed sample.

### U5 — Scale the workspace and improve measurement

- [ ] Measure inbox latency and filter behavior with 1,000 and 10,000 synthetic jobs. Add stable pagination and indexed filters/search where the measurements show a need. Edit [db.py](job_search/db.py) `list_jobs` and the inbox route in [web.py](job_search/web.py), then verify [matching.py](job_search/matching.py) behavior for saved filters and [views.py](job_search/views.py) on desktop and mobile.
- [ ] Extend [pilot.py](job_search/pilot.py), source observations and monitor reporting to measure first discovery, second-source coverage, provider acknowledgment and observed device delivery separately. Track median and P90 latency with sample counts, false closures, verified misses, duplicate pushes and offline gaps. Keep the older pilot results readable using their original definitions.
- [ ] Automate credential-free tests for provider fixtures, migrations and backup/restore on supported Python versions. Extend [test_browser.py](tests/test_browser.py) for searching, reviewing and exporting. Exercise windowless task installation in a temporary Windows workspace using [Install-Monitor.ps1](scripts/Install-Monitor.ps1).

**Exit check.** Filtering and pagination preserve saved searches and application history at both sample volumes. Upgrade measurement reports contain enough data to distinguish an unmeasured result from zero. Discovery and alerts work when the model, a source or an optional connector is unavailable.

### U6 — Compare the upgrade and release

- [ ] Run a seven-day side-by-side or matched-window comparison with the same filters, polling cadence and review rules. Use isolated test delivery for the comparison worker. Record verified unique leads and misses, source failures, duplicate/expired alerts, and discovery-to-device latency where observed. Review application time and accuracy alongside coverage and alert quality. [Comparison protocol](docs/upstream-audit.md#comparison-protocol)
- [ ] Validate the release on a restored database and then the existing Windows setup. Verify the silent installer is repeatable, the worker recovers after sleep and reboot, phone and desktop delivery open the posting, and the app remains usable with Ollama offline. Check backup integrity and rehearse rollback before updating the live workspace.
- [ ] Record the release decision, source list, feature defaults, benchmark results and any open issues. Enable upgraded sources and drafting only where they meet their checks. Update the README setup instructions and tag the tested release.

**Exit check.** Release review demonstrates that coverage or effort improves without regressing alert correctness or CV accuracy. The rollout and rollback steps have been exercised. After the release passes, publish the tested commits and tag.

### U7 — Optional off-PC monitoring

- [ ] Use U6 downtime and verified missed-lead data to decide whether an always-on worker is worth running. Reuse the existing Phase 7 scope if it is justified.
- [ ] Assign one polling and delivery owner per source. Keep cloud data limited to public posting and delivery state. Verify PC-off alert delivery, reconnection and reconciliation into one local inbox with no repeat alerts.

**Exit check.** A full PC-off trial adds measurable coverage and syncs each posting once when the PC returns.

### Checkpoint routine

1. Reproduce the target behavior and add focused unit tests before each feature commit. Run the relevant integration checks where a change crosses SQLite, a source adapter, the dashboard or ntfy.
2. Keep implementation, test verification and bug review separate. Include an Edge run for UI changes and a Windows task rehearsal for monitor changes. Record commands, results, sample counts and any live checks still pending.
3. Commit each verified feature. At each phase exit, record the results and issue links here and push the tested checkpoint to GitHub. Close a bug issue after the fix and its regression evidence are on GitHub.

## Decisions to record as we build

| When | Decision | Evidence to capture |
| --- | --- | --- |
| Phase 1 | Dashboard stack and migration scope | One complete workflow and a successful backup restore |
| Phase 2 | Which optional feeds and JobOps imports earn a place | Unique relevant results, source access and freshness |
| Phase 3 | Push preferences and quiet hours | Phone receipt, observed worker behavior and alert volume |
| Phase 4 | Model and quality target | Labelled comparison, GPU usage and runtime measurements |
| Phase 6 | Daily-use rollout | Pilot results and the user's review |
| Phase 7 | Whether off-PC monitoring is worth running | Required uptime, hosting costs and which data leaves the PC |
