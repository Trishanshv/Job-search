import io
import json

import pytest

from job_search.greenhouse import SourceError, fetch_board, normalize_board
from job_search.models import posting_key


def test_key_ignores_marketing_query_parameters():
    url = "https://example.com/careers?jobId=101"
    tracked = "https://example.com/careers?utm_campaign=alerts&jobId=101"
    assert posting_key(url) == posting_key(tracked)


def test_key_keeps_distinct_query_only_posting_ids():
    url = "https://example.com/careers?jobId="
    assert posting_key(url + "101") != posting_key(url + "102")


def test_key_keeps_distinct_hash_routed_postings():
    url = "https://example.com/careers#/roles/"
    assert posting_key(url + "101") != posting_key(url + "102")


def test_key_matches_greenhouse_job_id_across_employer_and_board_urls():
    board_url = "https://job-boards.greenhouse.io/example/jobs/12345"
    company_url = "https://example.com/careers?gh_jid=12345&utm_medium=email"
    assert posting_key(board_url) == posting_key(company_url)


@pytest.mark.parametrize("invalid_url", ["file:///local.txt", "relative/page", "https://"])
def test_key_requires_an_absolute_http_or_https_url(invalid_url):
    with pytest.raises(ValueError):
        posting_key(invalid_url)


def test_greenhouse_normalizes_posting_fields_and_keeps_date_meanings(board_payload):
    first, second = normalize_board("example", "Example", board_payload)

    assert first.company == "Example"
    assert first.title == "Software Engineer Intern"
    assert first.location == "Bengaluru, India"
    assert first.url.startswith("https://job-boards.greenhouse.io/example/jobs/12345")
    assert "Python services" in first.description
    assert "<p>" not in first.description
    assert first.posted_at.startswith("2026-11-28")
    assert not second.posted_at
    assert not first.deadline
    assert not second.deadline
    assert first.source == second.source == "greenhouse:example"
    assert first.external_id and second.external_id
    assert first.external_id != second.external_id


def test_fetch_board_requests_official_greenhouse_endpoint(board_payload, monkeypatch):
    url = "https://boards-api.greenhouse.io/v1/boards/example/jobs?content=true"

    class MockResponse(io.BytesIO):
        def geturl(self):
            return url

    def mock_urlopen(request, timeout):
        assert request.full_url == url
        assert timeout > 0
        return MockResponse(json.dumps(board_payload).encode("utf-8"))

    monkeypatch.setattr("job_search.greenhouse.urlopen", mock_urlopen)

    assert [posting.external_id for posting in fetch_board("example", "Example")] == ["12345", "12346"]


def test_malformed_provider_record_fails_the_entire_import(board_payload):
    board_payload["jobs"].append({"title": "Record missing ID and URL"})
    with pytest.raises(SourceError, match="malformed posting"):
        normalize_board("example", "Example", board_payload)



@pytest.mark.parametrize("base,application_suffix", [
    ("https://jobs.lever.co/example/decece5a-e474-46a8-a2f7-d886458b9c3e", "/apply"),
    ("https://jobs.eu.lever.co/example/decece5a-e474-46a8-a2f7-d886458b9c3e", "/apply"),
    ("https://jobs.ashbyhq.com/example/decece5a-e474-46a8-a2f7-d886458b9c3e", "/application"),
])
def test_provider_identity_matches_official_posting_and_application_paths(base, application_suffix):
    assert posting_key(base) == posting_key(base + application_suffix + "?utm_source=board")
    other = base.replace("decece5a-e474-46a8-a2f7-d886458b9c3e", "f282681a-dff4-45e1-bb5f-d85258137ebc")
    assert posting_key(base) != posting_key(other + application_suffix)
