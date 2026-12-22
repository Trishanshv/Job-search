import io
import json
from types import SimpleNamespace

import pytest

from job_search import career_pages as pages
from job_search.discovery import Source, fetch_source
from job_search.greenhouse import SourceError


HOST = "https://example.com"
ROOT = HOST + "/careers/"
ROBOTS = HOST + "/robots.txt"
SOURCE = Source("careerpage", ROOT, "Example Labs")
DETAIL = """<h1>Junior <span>Data Analyst</span></h1>
<p>Remote, India</p><p>Full-time</p><h2>Responsibilities</h2>
<p>Build analytics dashboards, support data pipelines and collaborate with engineering teams.</p>
<a href="/apply">Apply now</a>"""


def jsonld(value):
    return '<script type="application/ld+json">' + json.dumps(value) + '</script>'


@pytest.fixture
def site(monkeypatch):
    routes = {ROBOTS: (404, None, "")}
    calls, delays = [], []

    def request(url, address, timeout):
        assert address == "8.8.8.8"
        assert 0 < timeout <= 7
        calls.append(url)
        result = routes[url]
        return (200, None, result) if isinstance(result, str) else result

    monkeypatch.setattr(pages, "_request", request)
    monkeypatch.setattr(pages, "_public_address", lambda host: "8.8.8.8")
    monkeypatch.setattr(pages, "time", SimpleNamespace(monotonic=lambda: sum(delays), sleep=delays.append))
    return routes, calls, delays


@pytest.mark.parametrize("token", [
    "http://example.com/jobs", "https://example.com:8080", "https://john:pass@example.com",
    "https://127.0.0.1/", "https://[::1]/", "https://jobs.local", "https://localhost",
    "https://example.com\\@other.org", "https://example.com/careers/%2E%2E/admin",
])
def test_validation_rejects_unsafe_or_ambiguous_origins(token):
    with pytest.raises(ValueError):
        Source("careerpage", token, SOURCE.company).validated()


def test_career_pages_must_be_registered_explicitly():
    assert Source("careerpage", "https://EXAMPLE.com:443/careers/#jobs", SOURCE.company).validated() == SOURCE
    with pytest.raises(ValueError):
        Source("auto", ROOT, SOURCE.company).validated()


@pytest.mark.parametrize("address", ["10.0.0.1", "127.0.0.1", "169.254.169.254", "fc00::12", "::ffff:127.0.0.1"])
def test_mixed_public_and_private_dns_answers_stop_the_scan(monkeypatch, address):
    monkeypatch.setattr(pages.socket, "getaddrinfo", lambda *args, **kwargs: [
        (None, None, None, None, (ip, 443)) for ip in ("8.8.8.8", address)
    ])
    monkeypatch.setattr(pages, "_request", lambda *args: pytest.fail("No request should be made"))
    with pytest.raises(SourceError, match="public network"):
        fetch_source(SOURCE)


@pytest.mark.parametrize("rules", [
    "User-agent: *\nDisallow: /careers", (403, None, ""), (503, None, ""),
    "<!DOCTYPE html><html>Please sign in</html>", "User-agent: *\nCrawl-delay: 31",
])
def test_scan_stops_on_robots_denial_failure_or_delay_beyond_budget(site, rules):
    routes, calls, _ = site
    routes[ROBOTS] = rules
    with pytest.raises(SourceError):
        fetch_source(SOURCE)
    assert calls == [ROBOTS]


def test_redirects_are_checked_before_requesting_the_destination(site):
    routes, calls, _ = site
    routes[ROOT] = 301, "/jobs/", ""
    routes[HOST + "/jobs/"] = 302, "https://other.example.org/jobs/", ""
    with pytest.raises(SourceError, match="different hostname"):
        fetch_source(SOURCE)
    assert calls == [ROBOTS, ROOT, HOST + "/jobs/"]


def test_embedded_lists_validate_normalize_and_deduplicate_sightings(site):
    routes, calls, _ = site
    posting = {
        "@type": ["JobPosting"], "url": "intern", "title": "Backend Intern",
        "jobLocation": {"address": {"addressLocality": "Pune", "addressCountry": "IN"}},
        "description": "<p>Build services.</p>", "datePosted": "2026-11-12",
    }
    routes[ROOT] = jsonld({"@graph": [{"@type": "ItemList", "itemListElement": [
        {"item": posting}, {**posting, "url": "intern?utm_medium=email"},
        {**posting, "url": "https://unapproved.example.org/jobs/role"},
        {**posting, "url": "other", "datePosted": ["invalid"]}, {"@type": "JobPosting"},
    ]}]}) + '<a href="intern">Details</a>'
    scan = fetch_source(SOURCE)
    job, = scan.postings
    assert not scan.complete and not scan.confirmed_empty
    assert job.title == "Backend Intern" and job.job_type == "internship"
    assert job.external_id == job.url == ROOT + "intern"
    assert job.source == SOURCE.key and job.company == SOURCE.company
    assert "Pune" in job.location and "India" in job.location
    assert job.description == "Build services." and job.posted_at == "2026-11-12"
    assert calls == [ROBOTS, ROOT]


def test_structured_detail_links_and_html_fallback_skip_closed_or_unverified_pages(site):
    routes, calls, _ = site
    routes[ROOT] = jsonld({"@type": "ItemList", "itemListElement": [
        {"@type": "ListItem", "item": "analyst"}, {"@type": "ListItem", "url": "engineer"},
    ]}) + '<a href="closed">Closed</a><a href="dead">Missing</a><a href="/team">Us</a>'
    routes[ROOT + "analyst"] = DETAIL
    routes[ROOT + "engineer"] = jsonld({"@type": "JobPosting", "title": "Data Engineer"})
    routes[ROOT + "closed"] = DETAIL + "<p>Applications are closed.</p>"
    routes[ROOT + "dead"] = 404, None, ""
    scan = fetch_source(SOURCE)
    jobs = {job.title: job for job in scan.postings}
    assert set(jobs) == {"Junior Data Analyst", "Data Engineer"}
    assert jobs["Junior Data Analyst"].location == "Remote / India"
    assert jobs["Junior Data Analyst"].job_type == "full-time"
    assert jobs["Data Engineer"].url == ROOT + "engineer"
    assert not scan.complete and "Could not verify 1" in scan.message
    assert HOST + "/team" not in calls


def test_sitemap_index_obeys_origin_robots_and_delays(site):
    routes, calls, delays = site
    routes[ROBOTS] = "User-agent: *\nDisallow: /jobs/blocked\nCrawl-delay: 2\nSitemap: " + HOST + "/index.xml"
    routes[ROOT] = "<p>See our current openings</p>"
    routes[HOST + "/index.xml"] = """<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
        <sitemap><loc>https://example.com/jobs.xml</loc></sitemap>
        <sitemap><loc>https://unapproved.example.org/jobs.xml</loc></sitemap></sitemapindex>"""
    routes[HOST + "/jobs.xml"] = """<urlset>
        <url><loc>https://example.com/jobs/blocked</loc></url>
        <url><loc>https://example.com/jobs/analyst</loc></url>
        <url><loc>https://unapproved.example.org/jobs/analyst</loc></url></urlset>"""
    routes[HOST + "/jobs/analyst"] = DETAIL
    scan = fetch_source(SOURCE)
    assert [job.url for job in scan.postings] == [HOST + "/jobs/analyst"]
    assert calls == [ROBOTS, ROOT, HOST + "/index.xml", HOST + "/jobs.xml", HOST + "/jobs/analyst"]
    assert delays == [2] * 4


def test_doctype_sitemap_is_ignored_and_never_marks_the_board_empty(site):
    routes, calls, _ = site
    routes[ROOT] = "<div>Loading...</div>"
    routes[HOST + "/sitemap.xml"] = """<!DOCTYPE urlset [<!ENTITY place "https://example.com/jobs/1">]>
    <urlset><url><loc>&place;</loc></url></urlset>"""
    scan = fetch_source(SOURCE)
    assert not scan.postings and not scan.complete and not scan.confirmed_empty
    assert len(calls) == 3


@pytest.mark.parametrize(("url", "provider"), [
    ("https://jobs.lever.co/sample", "Lever"),
    ("https://boards.greenhouse.io/embed/job_board?for=sample", "Greenhouse"),
])
def test_embedded_board_is_suggested_but_never_fetched_without_approval(site, url, provider):
    routes, calls, _ = site
    routes[ROOT] = f'<iframe src="{url}"></iframe>'
    scan = fetch_source(SOURCE)
    assert not scan.postings and provider in scan.message and "sample" in scan.message
    assert calls == [ROBOTS, ROOT]


def test_rate_limit_interrupts_remaining_requests_but_keeps_verified_postings(site):
    routes, calls, _ = site
    routes[ROOT] = '<a href="one">One</a><a href="two">Two</a><a href="three">Three</a>'
    routes[ROOT + "one"] = DETAIL
    routes[ROOT + "two"] = 429, None, ""
    scan = fetch_source(SOURCE)
    assert len(scan.postings) == 1 and not scan.complete
    assert calls == [ROBOTS, ROOT, ROOT + "one", ROOT + "two"]


def test_bounded_scan_prioritizes_early_career_urls(site):
    routes, calls, _ = site
    routes[ROOT] = "".join(f'<a href="role-{n}">Role</a>' for n in range(30)) + '<a href="intern">Intern</a>'
    routes.update({ROOT + f"role-{n}": DETAIL for n in range(30)})
    routes[ROOT + "intern"] = DETAIL
    scan = fetch_source(SOURCE)
    assert calls[2] == ROOT + "intern"
    assert len(calls) == pages.MAX_REQUESTS and len(scan.postings) == pages.MAX_REQUESTS - 2
    assert "scan limit" in scan.message and not scan.complete


def test_https_uses_validated_address_and_bounds_response(monkeypatch):
    connections = []
    response = io.BytesIO(b"x" * 100)
    response.status = 200
    response.getheader = lambda key, default: default
    monkeypatch.setattr(pages, "MAX_BYTES", 20)
    monkeypatch.setattr(pages._PublicHTTPS, "request", lambda self, *args, **kwargs: self.connect())
    monkeypatch.setattr(pages._PublicHTTPS, "getresponse", lambda self: response)
    monkeypatch.setattr(pages.socket, "create_connection", lambda pair, timeout: connections.append(pair))
    monkeypatch.setattr(pages._PublicHTTPS, "close", lambda self: None)
    monkeypatch.setattr(pages.HTTPSConnection, "__init__", lambda self, host, timeout: self.__dict__.update(
        host=host, timeout=timeout, _context=SimpleNamespace(
            wrap_socket=lambda raw, server_hostname: connections.append(server_hostname))))
    with pytest.raises(SourceError, match="size limit"):
        pages._request(ROOT, "8.8.8.8", 5)
    assert connections == [("8.8.8.8", 443), "example.com"]
    assert response.closed
