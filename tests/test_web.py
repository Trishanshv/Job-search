from html.parser import HTMLParser
from http.client import HTTPConnection
from threading import Thread
from urllib.parse import urlencode

import pytest

from job_search.db import Store
from job_search.greenhouse import normalize_board
from job_search.web import create_server


class TokenParser(HTMLParser):
    token = None

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "input" and fields.get("name") == "csrf_token":
            self.token = fields.get("value")


@pytest.fixture
def dashboard(tmp_path):
    store = Store(tmp_path / "workspace.sqlite")
    store.initialize()
    server = create_server(store, port=0)
    host, port = server.server_address
    assert host == "127.0.0.1"
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield store, host, port
    finally:
        server.shutdown()
        worker.join(timeout=3)
        server.server_close()


def request(dashboard, path, fields=None, *, headers=None):
    _, host, port = dashboard
    connection = HTTPConnection(host, port, timeout=2)
    headers = dict(headers or {})
    try:
        if fields is None:
            connection.request("GET", path, headers=headers)
        else:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            connection.request(
                "POST",
                path,
                body=urlencode(fields),
                headers=headers,
            )
        response = connection.getresponse()
        return response.status, response.getheader("Location"), response.read().decode("utf-8")
    finally:
        connection.close()


def form_token(dashboard):
    status, _, body = request(dashboard, "/")
    assert status == 200
    parser = TokenParser()
    parser.feed(body)
    assert parser.token
    return parser.token


def test_dashboard_intake_pipeline_and_archive_via_http(dashboard):
    token = form_token(dashboard)
    status, _, _ = request(dashboard, "/health")
    assert status == 200

    status, _, _ = request(
        dashboard,
        "/jobs",
        {
            "csrf_token": token,
            "title": "Backend Software Intern",
            "company": "Example",
            "url": "https://example.com/jobs?jobId=42",
            "location": "Pune",
            "description": "Design <b>internal services</b>.",
        },
    )
    assert status == 303

    store, _, _ = dashboard
    jobs = store.list_jobs()
    assert len(jobs) == 1
    job_path = f"/jobs/{jobs[0]['id']}"
    for stage, note in [
        ("saved", "Interesting role"),
        ("applied", "Submitted via employer portal"),
        ("interview", "First round scheduled"),
    ]:
        status, _, _ = request(
            dashboard,
            job_path + "/stage",
            {"csrf_token": token, "stage": stage, "note": note},
        )
        assert status == 303
    status, _, body = request(dashboard, job_path)
    assert status == 200
    assert "Backend Software Intern" in body
    assert "First round scheduled" in body
    assert "<b>internal services</b>" not in body

    status, _, _ = request(
        dashboard, job_path + "/archive", {"csrf_token": token, "archived": "1"}
    )
    assert status == 303
    assert store.list_jobs() == []


def test_dashboard_imports_mocked_board_without_duplicate_records(dashboard, board_payload, monkeypatch):
    calls = []

    def fetch_board(token, company):
        calls.append((token, company))
        return normalize_board(token, company, board_payload)

    monkeypatch.setattr("job_search.web.fetch_board", fetch_board)
    token = form_token(dashboard)
    for _ in range(2):
        status, _, _ = request(
            dashboard,
            "/sources/greenhouse",
            {"csrf_token": token, "token": "example", "company": "Example"},
        )
        assert status == 303
    assert calls == [("example", "Example"), ("example", "Example")]
    store, _, _ = dashboard
    assert {job["title"] for job in store.list_jobs()} == {"Software Engineer Intern", "SDE I"}


def test_job_intake_rejects_mutation_without_form_token(dashboard):
    status, _, _ = request(
        dashboard,
        "/jobs",
        {"title": "Software Intern", "company": "Example", "url": "https://example.com/jobs/42"},
    )
    assert status in (400, 403)
    store, _, _ = dashboard
    assert store.list_jobs() == []


def test_dashboard_rejects_requests_for_a_nonlocal_host(dashboard):
    status, _, body = request(dashboard, "/", headers={"Host": "example.invalid"})
    assert status == 421
    assert "csrf_token" not in body


def test_job_intake_rejects_form_from_another_origin(dashboard):
    token = form_token(dashboard)
    status, _, _ = request(
        dashboard,
        "/jobs",
        {
            "csrf_token": token,
            "title": "Software Intern",
            "company": "Example",
            "url": "https://example.com/jobs/42",
        },
        headers={"Origin": "https://example.invalid"},
    )
    assert status == 403
    store, _, _ = dashboard
    assert store.list_jobs() == []


def test_malformed_provider_response_does_not_partially_import_board(dashboard, board_payload, monkeypatch):
    store, _, _ = dashboard
    original, _ = normalize_board("example", "Example", board_payload)
    job_id = store.save_posting(original)
    store.set_stage(job_id, "applied", "Already applied")

    board_payload["jobs"].append({"title": "Incomplete record"})

    def fetch_board(token, company):
        return normalize_board(token, company, board_payload)

    monkeypatch.setattr("job_search.web.fetch_board", fetch_board)
    token = form_token(dashboard)
    status, _, body = request(
        dashboard,
        "/sources/greenhouse",
        {"csrf_token": token, "token": "example", "company": "Example"},
    )

    assert status == 502
    assert "No jobs were imported" in body
    assert [job["id"] for job in store.list_jobs()] == [job_id]
    assert store.get_job(job_id)["stage"] == "applied"
    assert store.stage_history(job_id)[0]["note"] == "Already applied"


def test_dashboard_accepts_description_when_no_posting_link_is_available(dashboard):
    token = form_token(dashboard)
    status, _, _ = request(
        dashboard,
        "/jobs",
        {
            "csrf_token": token,
            "title": "Software Engineer Intern",
            "company": "Example",
            "url": "",
            "description": "Work on backend tooling.",
        },
    )
    assert status == 303
    store, _, _ = dashboard
    job, = store.list_jobs()
    assert job["url"] == ""
    assert job["description"] == "Work on backend tooling."


def test_dashboard_saves_profile_preferences(dashboard):
    token = form_token(dashboard)
    status, _, _ = request(
        dashboard,
        "/settings",
        {
            "csrf_token": token,
            "roles": "Data, Backend",
            "locations": "Hyderabad, Remote India",
            "max_years": "3",
        },
    )
    assert status == 303
    status, _, body = request(dashboard, "/settings")
    assert status == 200
    assert "Data, Backend" in body
    assert "Hyderabad, Remote India" in body
    store, _, _ = dashboard
    assert store.get_preferences()["max_years"] == 3
