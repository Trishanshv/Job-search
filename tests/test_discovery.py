from urllib.parse import parse_qs, urlsplit

import pytest

from job_search.discovery import Source, fetch_source, normalize_ashby, normalize_lever


def test_lever_normalizes_job_identity_location_and_job_type(lever_payload):
    source = Source("lever", "example", "Example Labs")
    scan = normalize_lever(source.token, source.company, lever_payload)

    assert scan.complete
    posting, = scan.postings
    assert posting.source == source.key
    assert posting.external_id == "7010458b-3720-44ab-b34d-01d86ea57d16"
    assert posting.url == lever_payload[0]["hostedUrl"]
    assert posting.company == "Example Labs"
    assert posting.title == "Backend Software Intern"
    assert posting.job_type == "internship"
    assert "Pune, India" in posting.location
    assert "Bengaluru, India" in posting.location
    assert "Python services" in posting.description
    assert "years of experience" in posting.description
    assert "<li>" not in posting.description


def test_auto_detection_uses_only_official_board_hosts():
    assert Source("auto", "https://jobs.eu.lever.co/example/a-posting", "Example").validated() == Source(
        "lever", "eu:example", "Example")
    with pytest.raises(ValueError):
        Source("auto", "https://jobs.lever.co.example.org/example", "Example").validated()


def test_ashby_ignores_unlisted_roles_and_preserves_publish_date(ashby_payload):
    source = Source("ashby", "example", "Example Labs")
    scan = normalize_ashby(source.token, source.company, ashby_payload)

    assert scan.complete
    posting, = scan.postings
    assert posting.source == source.key
    assert posting.external_id == ashby_payload["jobs"][0]["id"]
    assert posting.url == ashby_payload["jobs"][0]["jobUrl"]
    assert posting.title == "Entry-Level Data Engineer"
    assert posting.job_type == "full-time"
    assert "Bengaluru, India" in posting.location
    assert "Pune, India" in posting.location
    assert posting.posted_at.startswith("2026-12-02")
    assert not posting.deadline
    assert scan.unlisted_ids == (ashby_payload["jobs"][1]["id"],)


def test_lever_pagination_uses_eu_host_and_accumulates_complete_board(lever_payload, monkeypatch):
    example = lever_payload[0]

    def item(number):
        url = f"https://jobs.eu.lever.co/example/fixture-{number}"
        return {**example, "id": f"fixture-{number}", "hostedUrl": url}

    def fetch(url, host):
        parts = urlsplit(url)
        assert host == parts.hostname == "api.eu.lever.co"
        assert parts.path == "/v0/postings/example"
        query = parse_qs(parts.query)
        assert query["mode"] == ["json"]
        assert query["limit"] == ["100"]
        if query["skip"] == ["0"]:
            return [item(index) for index in range(100)]
        assert query["skip"] == ["100"]
        return [item(100)]

    monkeypatch.setattr("job_search.discovery.fetch_payload", fetch)
    source = Source("lever", "https://jobs.eu.lever.co/example", "Example Labs")
    scan = fetch_source(source)

    assert scan.complete
    assert len(scan.postings) == 101
    assert scan.postings[-1].external_id == "fixture-100"
    assert {posting.source for posting in scan.postings} == {"lever:eu:example"}


def test_bad_lever_row_retains_good_postings_but_marks_board_partial(lever_payload):
    lever_payload.append({"text": "Unidentifiable role"})
    scan = normalize_lever("example", "Example Labs", lever_payload)

    assert not scan.complete
    assert scan.message
    assert [posting.title for posting in scan.postings] == ["Backend Software Intern"]


def test_greenhouse_provider_count_mismatch_is_partial(board_payload, monkeypatch):
    board_payload["meta"]["total"] += 1
    monkeypatch.setattr("job_search.discovery.fetch_payload", lambda _url, _host: board_payload)

    scan = fetch_source(Source("greenhouse", "example", "Example Labs"))

    assert not scan.complete
    assert len(scan.postings) == 2


def test_malformed_greenhouse_metadata_keeps_positive_sightings(board_payload, monkeypatch):
    board_payload["meta"] = "unreadable"
    monkeypatch.setattr("job_search.discovery.fetch_payload", lambda _url, _host: board_payload)
    scan = fetch_source(Source("greenhouse", "example", "Example Labs"))
    assert not scan.complete
    assert len(scan.postings) == 2
