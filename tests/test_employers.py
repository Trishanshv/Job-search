import json
from urllib.error import HTTPError

import pytest

from job_search import employers
from job_search.db import Store
from job_search.discovery import STARTER_SOURCES, Source, fetch_source
from job_search.greenhouse import SourceError


KEKA = Source("keka", "new-employer", "Example Labs")
WORKDAY = Source("workday", "new-employer.wd108:India_Tech", "Example Labs")


@pytest.mark.parametrize(("url", "expected"), [
    ("https://new-employer.keka.com/careers", KEKA),
    ("https://NEW-EMPLOYER.keka.com/careers/jobdetails/219?source=test", KEKA),
    ("https://new-employer.wd108.myworkdayjobs.com/en-US/India_Tech/job/Pune/Engineer_R200", WORKDAY),
    ("https://new-employer.wd108.myworkdayjobs.com/India_Tech/", WORKDAY),
])
def test_official_tenant_and_posting_links_map_to_repeatable_tokens(url, expected):
    assert Source("auto", url, expected.company).validated() == expected
    assert Source(expected.provider, url, expected.company).validated().validated() == expected


@pytest.mark.parametrize(("provider", "token"), [
    ("auto", "https://tenant.wd3.myworkdayjobs.com.example.org/External"),
    ("auto", "https://tenant.wd3.myworkdayjobs.com/wday/cxs/tenant/External/jobs"),
    ("auto", "https://tenant.wd3.myworkdayjobs.com/../external"),
    ("auto", "https://tenant.wd2.myworkdayjobs.com/en-US/"),
    ("auto", "http://tenant.keka.com/careers"),
    ("auto", "https://tenant.keka.com:8080/careers"),
    ("auto", "https://user@tenant.keka.com/careers"),
    ("auto", "https://www.keka.com/careers"),
    ("keka", "tenant.keka.com"),
    ("keka", "https://tenant.keka.com/account"),
    ("workday", "tenant.wd5:India/../Test"),
    ("workday", "https://tenant.keka.com/careers"),
])
def test_unknown_and_mismatched_tenants_are_rejected(provider, token):
    with pytest.raises(ValueError):
        Source(provider, token, "Test Labs").validated()


def test_starter_boards_have_distinct_valid_source_keys():
    sources = [Source(*data) for data in STARTER_SOURCES]
    assert all(source.validated() == source for source in sources)
    assert len({source.key for source in sources}) == len(sources)


def test_keka_rejects_structured_dates_without_losing_valid_rows():
    rows = [{"id": 1, "title": "Python Intern", "publishedOn": {"date": "2026-01-01"}},
            {"id": 2, "title": "Software Intern"}]
    scan = employers._collect(rows, lambda row: employers._keka_posting(KEKA, row))
    assert not scan.complete and [p.external_id for p in scan.postings] == ["2"]


def test_workday_capped_pages_seed_then_notify_without_closing(tmp_path, monkeypatch):
    store = Store(tmp_path / "db.sqlite3")
    store.initialize()
    store.configure_monitor("fixture-only-alert-topic", True)
    sid = store.save_source(WORKDAY)
    monkeypatch.setattr(employers, "WORKDAY_MAX_PAGES", 1)
    monkeypatch.setattr(employers, "WORKDAY_PAGE_SIZE", 1)
    for key in (11, 12, 12):
        page = {"total": 50, "jobPostings": [{"title": "Software Engineer Intern",
                "locationsText": "Pune, India", "externalPath": f"/job/Pune/Intern_R{key}"}]}
        monkeypatch.setattr(employers, "_workday_page", lambda *_: page)
        scan = fetch_source(WORKDAY)
        assert not scan.complete and scan.baseline_ready
        store.record_scan(sid, scan)
        assert len(store.outbox()) == (0 if key == 11 else 1)
    assert all(job["listing_state"] == "open" for job in store.list_jobs())


def test_keka_uses_only_the_current_employers_public_feed(monkeypatch):
    token = "2840cd87-3b61-4050-ba39-8a239be56efe"
    calls = []

    def page(url, host, accept):
        calls.append((url, host, accept))
        return f'<link href="/ats/documents/{token}/careerportal/logo.png">'.encode()

    def feed(url, host):
        calls.append((url, host))
        return [{
            "id": 219, "title": "AI Engineering Intern", "jobType": 2,
            "jobLocations": [{"name": "Pune", "city": "Pune", "countryCode": "IN"},
                             {"city": "Bengaluru", "countryName": "India"}],
            "experience": "0-1 year", "description": "<p>Build ML services.</p>",
            "publishedOn": "2026-12-10T12:00:00Z",
        }]

    monkeypatch.setattr(employers, "fetch_bytes", page)
    monkeypatch.setattr(employers, "fetch_payload", feed)
    scan = fetch_source(KEKA)
    host = "new-employer.keka.com"
    assert calls == [(f"https://{host}/careers", host, "text/html"),
                     (f"https://{host}/careers/api/embedjobs/default/active/{token}", host)]
    assert scan.complete
    posting, = scan.postings
    assert posting.external_id == "219"
    assert posting.url == f"https://{host}/careers/jobdetails/219"
    assert posting.job_type == "internship"
    assert "Pune" in posting.location and "Bengaluru" in posting.location and "India" in posting.location
    assert "0-1 year" in posting.description and "Build ML services." in posting.description
    assert "<p>" not in posting.description
    assert posting.posted_at == "2026-12-10T12:00:00Z"


def test_missing_keka_feed_is_an_error_and_malformed_rows_are_partial(monkeypatch):
    monkeypatch.setattr(employers, "fetch_bytes", lambda *args: b"<title>Unavailable</title>")
    with pytest.raises(SourceError):
        fetch_source(KEKA)
    monkeypatch.setattr(employers, "fetch_bytes", lambda *args:
                        b"/ats/documents/2840cd87-3b61-4050-ba39-8a239be56efe/careerportal/logo.png")
    monkeypatch.setattr(employers, "fetch_payload", lambda *args: [
        {"id": 22, "title": "Backend developer"}, {"id": "/bad-id", "title": "Opaque"},
    ])
    scan = fetch_source(KEKA)
    assert not scan.complete and len(scan.postings) == 1


def workday_row(number):
    return {"title": "Software Intern", "externalPath": f"/job/Hyderabad/Software-Intern_JR{number}",
            "locationsText": "Hyderabad, India", "postedOn": "Posted Yesterday"}


def test_workday_uses_corresponding_requisition_and_only_reported_location_evidence(monkeypatch):
    rows = [{**workday_row(1), "locationsText": "2 Locations",
             "externalPath": "/job/US/Software-Intern_JR500-2", "bulletFields": ["Other", "JR500"],
             "location": "Seattle", "additionalLocations": ["Mumbai, India"]},
            {**workday_row(2), "locationsText": "3 Locations", "bulletFields": ["JR999"]}]
    monkeypatch.setattr(employers, "_workday_page", lambda *args: {"total": 2, "jobPostings": rows})
    first, second = fetch_source(WORKDAY).postings
    assert first.external_id == "JR500"
    assert first.location == "Seattle / Mumbai, India"
    assert second.external_id == "JR2"
    assert second.location == "Multiple locations"


def test_workday_reads_count_once_then_paginates_with_public_cxs_request(monkeypatch, tmp_path):
    calls = []

    class Response:
        def __init__(self, request, timeout):
            self.request = request
            self.data = json.loads(request.data)
            assert timeout <= 15 and request.get_method() == "POST"
            assert request.full_url == "https://new-employer.wd108.myworkdayjobs.com/wday/cxs/new-employer/India_Tech/jobs"
            calls.append(self.data["offset"])

        def geturl(self):
            return self.request.full_url

        def read(self, maximum):
            assert maximum == employers.MAX_RESPONSE + 1
            offset = self.data["offset"]
            end = min(offset + self.data["limit"], 21)
            return json.dumps({"total": 21 if offset == 0 else 0,
                               "jobPostings": [workday_row(i) for i in range(offset, end)]}).encode()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    monkeypatch.setattr(employers, "urlopen", Response)
    scan = fetch_source(WORKDAY)
    assert calls == [0, 20]
    assert scan.complete and len(scan.postings) == 21
    posting = scan.postings[0]
    assert posting.url == "https://new-employer.wd108.myworkdayjobs.com/India_Tech/job/Hyderabad/Software-Intern_JR0"
    assert posting.external_id == "JR0"
    assert posting.location == "Hyderabad, India"
    assert posting.posted_at == ""
    store = Store(tmp_path / "trial.sqlite3")
    store.initialize()
    store.configure_monitor("test-fixture-topic-community", True)
    source_id = store.save_source(WORKDAY)
    store.record_scan(source_id, scan)
    assert store.outbox() == []
    assert source_id in store.alert_baselines()
    monkeypatch.setattr(employers, "_workday_page",
                        lambda *args: {"total": 1, "jobPostings": [workday_row(22)]})
    store.record_scan(source_id, fetch_source(WORKDAY))
    assert len(store.outbox()) == 1


@pytest.mark.parametrize("path", ["https://example.org/job/evil", "/job/../Staff", "/job/%2e%2e/Staff",
                                  "/job/Hidden\\Path", "/job/Hidden?redirect=example.org", "/job/"])
def test_workday_rejects_invalid_job_paths_and_keeps_positive_sightings(monkeypatch, path):
    rows = [workday_row(1), {**workday_row(2), "externalPath": path}]
    monkeypatch.setattr(employers, "_workday_page", lambda *args: {"total": len(rows), "jobPostings": rows})
    result = fetch_source(WORKDAY)
    assert not result.complete
    assert [job.external_id for job in result.postings] == ["JR1"]


def test_workday_incomplete_pages_and_bounded_scans_never_establish_closure(monkeypatch):
    monkeypatch.setattr(employers, "WORKDAY_PAGE_SIZE", 2)
    page = {"total": 3, "jobPostings": [workday_row(1), workday_row(2)]}
    monkeypatch.setattr(employers, "_workday_page", lambda *args: page)
    result = fetch_source(WORKDAY)
    assert not result.complete and len(result.postings) == 2
    assert "repeated" in result.message
    monkeypatch.setattr(employers, "WORKDAY_MAX_PAGES", 1)
    result = fetch_source(WORKDAY)
    assert not result.complete and "limit" in result.message


def test_workday_429_and_unverified_empty_are_not_confirmed_zero(monkeypatch):
    def throttled(request, timeout):
        raise HTTPError(request.full_url, 429, "Too many requests", {}, None)

    monkeypatch.setattr(employers, "urlopen", throttled)
    with pytest.raises(SourceError, match="429"):
        fetch_source(WORKDAY)
    for total in (None, False, 12):
        monkeypatch.setattr(employers, "_workday_page", lambda *args: {"total": total, "jobPostings": []})
        assert not fetch_source(WORKDAY).complete
    monkeypatch.setattr(employers, "_workday_page", lambda *args: {"total": 0, "jobPostings": []})
    result = fetch_source(WORKDAY)
    assert result.confirmed_empty and result.complete
