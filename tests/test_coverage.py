from email.message import EmailMessage
import json
import time

import pytest

from job_search.coverage import (
    board_alert_links,
    import_jsonld,
    jobops_rows,
    normalize_personio,
    normalize_smartrecruiters,
    normalize_workable,
    remote_preview,
)


def test_smartrecruiters_normalizes_posting_and_marks_truncated_page_partial():
    url = "https://jobs.smartrecruiters.com/Example/742550711222070-backend-intern"
    listing = {
        "id": "742550711222070",
        "name": "Backend Intern",
        "location": {"city": "Pune", "region": "Maharashtra", "country": "in"},
        "typeOfEmployment": {"label": "Internship"},
        "jobAdUrl": url,
        "releasedDate": "2026-12-03T09:00:00.000Z",
        "jobAd": {"jobDescription": {"text": "<p>Implement Python features.</p>"}},
    }
    scan = normalize_smartrecruiters("Example", "Example Labs", {"content": [listing], "totalFound": 2})

    assert not scan.complete
    posting, = scan.postings
    assert posting.title == "Backend Intern"
    assert posting.company == "Example Labs"
    assert posting.url == url
    assert posting.external_id == listing["id"]
    assert posting.job_type == "internship"
    assert "Pune" in posting.location
    assert posting.posted_at.startswith("2026-12-03")
    assert "Implement Python features." in posting.description


def test_personio_extracts_offices_description_and_posting_link():
    xml = b"""<workzag-jobs>
      <position>
        <id>4128030</id><name>Data Engineering Intern</name>
        <office>Bengaluru, India</office>
        <additionalOffices><office>Pune, India</office></additionalOffices>
        <employmentType>intern</employmentType>
        <createdAt>2026-12-03T12:00:00+01:00</createdAt>
        <jobDescriptions><jobDescription><name>What you will do</name>
          <value>&lt;p&gt;Work with the data platform team.&lt;/p&gt;</value>
        </jobDescription></jobDescriptions>
      </position>
    </workzag-jobs>"""
    scan = normalize_personio("example", "Example Labs", xml)

    assert scan.complete
    posting, = scan.postings
    assert posting.external_id == "4128030"
    assert posting.url == "https://example.jobs.personio.de/job/4128030"
    assert posting.job_type == "internship"
    assert "Bengaluru" in posting.location and "Pune" in posting.location
    assert "Work with the data platform team." in posting.description
    assert "<p>" not in posting.description


def test_workable_handles_non_remote_rows_without_claiming_complete_coverage():
    url = "https://apply.workable.com/example/j/98AC773219/"
    scan = normalize_workable("example", "Example Labs", {"jobs": [{
        "id": "0987", "shortcode": "98AC773219", "title": "Software Engineer",
        "url": url, "city": "Pune", "state": "Maharashtra", "country": "India",
        "employment_type": "Full-time", "telecommuting": False, "published_on": "2026-12-03",
        "description": "<p>Build internal Python services.</p>",
    }]})

    assert not scan.complete
    assert scan.message
    posting, = scan.postings
    assert posting.url == url
    assert posting.external_id == "98AC773219"
    assert posting.job_type == "full-time"
    assert posting.posted_at == "2026-12-03"
    assert "Pune" in posting.location
    assert "remote" not in posting.location.lower()
    assert "Build internal Python services." in posting.description


def test_workable_preserves_internship_title_when_schedule_says_full_time():
    scan = normalize_workable("example", "Example Labs", {"jobs": [{
        "shortcode": "817E5B44D1", "title": "Full Stack Developer Intern",
        "url": "https://apply.workable.com/example/j/817E5B44D1/",
        "city": "Bengaluru", "country": "India",
        "employment_type": "Full-time", "telecommuting": False,
        "published_on": "2026-12-01",
    }]})

    posting, = scan.postings
    assert posting.job_type == "internship"
    assert posting.posted_at == "2026-12-01"


def test_jsonld_reads_jobposting_from_graph_and_preserves_source_dates():
    page_url = "https://example.com/careers/software-intern"
    structured = {
        "@context": "https://schema.org",
        "@graph": [
            {"@type": "WebPage", "name": "Careers"},
            {
                "@type": "JobPosting",
                "title": "Software Engineer Intern",
                "hiringOrganization": {"@type": "Organization", "name": "Example Labs"},
                "description": "<p>Develop Python services.</p>",
                "employmentType": "INTERN",
                "datePosted": "2026-12-02",
                "validThrough": "2026-12-28",
                "jobLocation": {"address": {"addressLocality": "Pune", "addressCountry": "IN"}},
            },
        ],
    }
    html = f'<script type="application/ld+json">{json.dumps(structured)}</script>'
    job, = import_jsonld(page_url, html)

    assert job.title == "Software Engineer Intern"
    assert job.company == "Example Labs"
    assert job.url == page_url
    assert job.job_type == "internship"
    assert "Pune" in job.location
    assert "Develop Python services." in job.description
    assert job.posted_at == "2026-12-02"
    assert job.deadline == "2026-12-28"


def test_jsonld_rejects_multiple_postings_that_fall_back_to_the_same_page_url():
    data = [
        {"@type": "JobPosting", "title": title, "hiringOrganization": {"name": "Example Labs"}}
        for title in ("Backend Engineer", "Data Engineer")
    ]

    with pytest.raises(ValueError, match="share the same link"):
        import_jsonld("https://example.com/careers", json.dumps(data))


def test_jobops_import_accepts_wrapped_and_direct_api_shapes():
    result = {"jobs": [{
        "id": "job-123",
        "source": "indeed",
        "sourceJobId": "source-432",
        "title": "Entry-Level Data Analyst",
        "employer": "Example Labs",
        "jobUrl": "https://example.com/careers/432",
        "location": "Hyderabad, India",
        "datePosted": "2026-12-01",
        "deadline": "2026-12-18",
        "jobDescription": "Build analytics reports.",
    }]}
    direct, = jobops_rows(result)
    wrapped, = jobops_rows({"success": True, "data": result})

    assert wrapped == direct
    assert direct.title == "Entry-Level Data Analyst"
    assert direct.company == "Example Labs"
    assert direct.location == "Hyderabad, India"
    assert direct.url == "https://example.com/careers/432"
    assert direct.posted_at == "2026-12-01"
    assert direct.deadline == "2026-12-18"


def test_board_alerts_extract_unique_supported_postings_and_skip_general_links():
    expected = {
        "https://www.linkedin.com/jobs/view/4321000123",
        "https://in.indeed.com/viewjob?jk=7bfe28aebc6b637d",
        "https://www.naukri.com/job-listings-backend-intern-example-labs-pune-061226002234",
        "https://wellfound.com/jobs/1900023-software-engineer-intern",
    }
    unsupported = {
        "https://www.linkedin.com/jobs/search/?keywords=intern",
        "https://in.indeed.com/jobs?q=software",
        "https://www.naukri.com/software-intern-jobs",
        "https://wellfound.com/company/example-labs",
        "https://example.invalid/jobs/1900023-software-engineer-intern",
    }
    message = EmailMessage()
    message["Subject"] = "Sample saved-search email"
    message.set_content("\n".join(sorted(expected | unsupported)))
    links = "".join(f'<a href="{url}">Opening</a>' for url in sorted(expected | unsupported))
    message.add_alternative(links, subtype="html")

    matches = board_alert_links(message.as_string())

    assert {url for _, url in matches} == expected
    assert len(matches) == len(expected)
    assert all(label for label, _ in matches)


def test_himalayas_preview_preserves_link_and_filters_expiry_and_timezone(monkeypatch):
    future = int(time.time()) + 24 * 60 * 60
    live_url = "https://himalayas.app/companies/example/jobs/software-engineer?campaign=feed"

    def posting(title, url, expiry, zones):
        return {"title": title, "companyName": "Example Labs", "expiryDate": expiry,
                "timezoneRestrictions": zones, "applicationLink": url}

    def fetch(url, host):
        assert host == "himalayas.app"
        assert "country=IN" in url and "seniority=Entry-level" in url
        return {"jobs": [
            posting("India Eligible", live_url, future, [5.5]),
            posting("Expired", "https://example.com/careers/old", 1, []),
            posting("Timezone Restricted", "https://example.com/careers/2", future, [-7]),
        ]}

    monkeypatch.setattr("job_search.coverage.fetch_payload", fetch)
    assert remote_preview() == [("India Eligible", "Example Labs", live_url)]
