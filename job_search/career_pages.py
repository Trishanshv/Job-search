"""Bounded, presence-only discovery on an explicitly registered employer site."""

from dataclasses import replace
from html.parser import HTMLParser
from http.client import HTTPSConnection, HTTPException
from ipaddress import ip_address, ip_network
import json
import re
import socket
import time
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree

from .coverage import _jobposting, _objects
from .discovery import PROVIDERS, Scan, Source
from .greenhouse import SourceError
from .matching import FOREIGN, GLOBAL, INDIA
from .models import Posting, job_kind, posting_key


USER_AGENT = "PersonalJobSearch/1.0"
MAX_REQUESTS = 12
MAX_SECONDS = 30
MAX_BYTES = 2_000_000
MAX_POSTINGS = 200
MAX_LINKS = 500
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
DETAIL_PATH = re.compile(r"/(?:careers?|positions?|openings?|jobs?|vacanc(?:y|ies)|roles?)/[^/?]", re.I)
EARLY_ROLE = re.compile(r"intern|graduate|junior|trainee|fresher|entry[-_ ]level|apprentice", re.I)
JOB_SIGNALS = re.compile(r"\b(?:engineer|developer|analyst|scientist|intern(?:ship)?|manager|designer|architect|specialist)\b", re.I)
INACTIVE = re.compile(r"no longer (?:accepting|available|open)|applications? (?:are )?closed|position (?:is|has been) filled", re.I)


def validate_career_url(url):
    """Validate syntax at registration. Check all DNS results before each scan."""
    if not isinstance(url, str) or len(url) > 2048 or re.search(r"[\s\\\x00-\x1f\x7f]", url):
        raise ValueError("Use a public HTTPS employer careers URL.")
    parts = urlsplit(url)
    host = parts.hostname or ""
    if (parts.scheme != "https" or parts.username is not None or parts.port not in (None, 443)
            or len(host) > 253 or "." not in host or not host.rsplit(".", 1)[-1].isalpha()
            or host.endswith((".local", ".lan", ".internal", ".localhost", ".home.arpa"))
            or not all(LABEL.fullmatch(label) for label in host.split("."))):
        raise ValueError("Use a public HTTPS employer hostname without credentials or a custom port.")
    path = parts.path or "/"
    if any(part in {".", ".."} for part in unquote(path).split("/")) or "\\" in unquote(path):
        raise ValueError("Use the canonical employer careers URL.")
    return urlunsplit(("https", host, quote(path, safe="/:@!$&'()*+,;=-._~%"), quote(parts.query, safe="=&!$'()*+,;:@/?%"), ""))


def _public_address(host):
    try:
        addresses = {ip_address(row[4][0]) for row in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    except (OSError, ValueError) as error:
        raise SourceError("Could not resolve the employer hostname.") from error
    if not addresses:
        raise SourceError("The employer hostname has no public address.")
    for address in addresses:
        target = address
        if address.version == 6:
            if address in ip_network("64:ff9b::/96"):
                target = ip_address(int(address) & 0xffffffff)
            elif address.ipv4_mapped:
                target = address.ipv4_mapped
        if not target.is_global or target.is_multicast or target.is_reserved:
            raise SourceError("Career pages must resolve only to public network addresses.")
    return str(min(addresses, key=lambda item: (item.version, int(item))))


class _PublicHTTPS(HTTPSConnection):
    """Connect to the checked IP while retaining the original TLS name and Host header."""

    def __init__(self, host, address, timeout):
        super().__init__(host, timeout=timeout)
        self.address = address

    def connect(self):
        raw = socket.create_connection((self.address, 443), timeout=self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except OSError:
            raw.close()
            raise


def _request(url, address, timeout):
    parts = urlsplit(url)
    connection = _PublicHTTPS(parts.hostname, address, timeout)
    try:
        path = urlunsplit(("", "", parts.path, parts.query, ""))
        connection.request("GET", path, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
        with connection.getresponse() as response:
            if response.status != 200:
                return response.status, response.getheader("Location"), ""
            if response.getheader("Content-Encoding", "identity").lower() != "identity":
                raise SourceError("Unsupported career-page response encoding.")
            body = response.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise SourceError("Career page exceeded the per-page size limit.")
            return response.status, None, body.decode("utf-8-sig", errors="replace")
    except (HTTPException, OSError) as error:
        raise SourceError("Could not read the employer careers site.") from error
    finally:
        connection.close()


class _Site:
    def __init__(self, root):
        self.host = urlsplit(root).hostname
        self.address = _public_address(self.host)
        self.deadline = time.monotonic() + MAX_SECONDS
        self.remaining = MAX_REQUESTS
        self.next_request = 0
        self.robots = None
        robots_url = urljoin(root, "/robots.txt")
        _, rules = self.get(robots_url)
        if re.search(r"<(?:html|!doctype)\b", rules, re.I):
            raise SourceError("The employer returned a web page in place of robots.txt.")
        self.robots = RobotFileParser(robots_url)
        try:
            self.robots.parse(rules.splitlines())
            rate = self.robots.request_rate(USER_AGENT)
            self.delay = max(0.25, self.robots.crawl_delay(USER_AGENT) or 0,
                             rate.seconds / rate.requests if rate and rate.requests else 0)
            self.next_request = time.monotonic() + self.delay
        except (ValueError, OverflowError) as error:
            raise SourceError("Could not verify the employer's robots.txt policy.") from error

    def get(self, url):
        for _ in range(4):
            url = validate_career_url(url)
            if urlsplit(url).hostname != self.host:
                raise SourceError("Add the destination careers site explicitly to follow a different hostname.")
            if self.robots and not self.robots.can_fetch(USER_AGENT, url):
                raise SourceError("The employer's robots.txt excludes this path.")
            now = time.monotonic()
            if not self.remaining or max(now, self.next_request) >= self.deadline:
                raise SourceError("Career page scan reached its request or time limit.")
            if self.next_request > now:
                time.sleep(self.next_request - now)
            self.remaining -= 1
            status, redirect, text = _request(url, self.address, max(0.1, min(7, self.deadline - time.monotonic())))
            if self.robots:
                self.next_request = time.monotonic() + self.delay
            if status in {301, 302, 303, 307, 308} and redirect:
                url = urljoin(url, redirect)
                continue
            if self.robots is None and status in {404, 410}:
                return url, ""
            if status != 200:
                if status in {429, 503}:
                    self.remaining = 0
                raise SourceError(f"Employer site returned HTTP {status}.")
            return url, text
        raise SourceError("Too many same-site redirects on the employer careers site.")


class _Page(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.links = []
        self.chunks = []
        self.heading = []
        self.body = []
        self._json = self._hidden = self._heading = False
        try:
            self.feed(text)
            self.close()
        except AssertionError as error:
            raise SourceError("Malformed employer career page.") from error

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script":
            self._json = (attrs.get("type") or "").split(";")[0].strip().lower() == "application/ld+json"
        if tag in {"script", "style"}:
            self._hidden = True
        if tag == "h1":
            self._heading = not self.heading
        if tag in {"a", "iframe"} and len(self.links) < MAX_LINKS:
            if link := attrs.get("href" if tag == "a" else "src"):
                self.links.append(link)

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self._json = self._hidden = False
        if tag == "h1":
            self._heading = False

    def handle_data(self, data):
        if self._json:
            try:
                self.chunks.append(json.loads(data))
            except (ValueError, RecursionError):
                pass
        if self._heading:
            self.heading.append(data)
        elif self.heading and not self._hidden and data.strip():
            self.body.append(" ".join(data.split()))


def _official_board(url, employer):
    try:
        parts = urlsplit(url)
        if (parts.hostname in {"boards.greenhouse.io", "job-boards.greenhouse.io"}
                and parts.path.startswith("/embed/")):
            token, = parse_qs(parts.query).get("for", [])
            if not re.fullmatch(r"[\w-]{1,100}", token, re.ASCII):
                return None
            return Source("greenhouse", token, employer).validated()
        board = Source("auto", url, employer).validated()
        return board if board.provider != "careerpage" else None
    except ValueError:
        return None


def _detail_url(url):
    parts = urlsplit(url)
    return bool(DETAIL_PATH.search(parts.path) or re.search(r"(?:^|&)(?:job|opening|position)_?id=", parts.query, re.I))


def _structured(page, page_url, source):
    items = []
    for item in _objects(page.chunks):
        types = item.get("@type")
        types = types if isinstance(types, list) else [types]
        if "ListItem" in types and len(page.links) < MAX_LINKS:
            link = item.get("url") or item.get("item")
            if isinstance(link, dict):
                link = link.get("url") or link.get("@id")
            if isinstance(link, str):
                page.links.append(link)
        if any(kind in ("JobPosting", "https://schema.org/JobPosting") for kind in types):
            items.append(item)
    for item in items[:MAX_POSTINGS]:
        try:
            if len(items) > 1 and not (item.get("url") or item.get("mainEntityOfPage") or item.get("@id")):
                continue
            if not item.get("hiringOrganization"):
                item = {**item, "hiringOrganization": {"name": source.company}}
            posting = _jobposting(page_url, item).validated()
            url = validate_career_url(posting.url)
            if urlsplit(url).hostname != urlsplit(page_url).hostname and not _official_board(url, source.company):
                continue
            if not isinstance(posting.deadline, str) or not isinstance(posting.posted_at, str):
                continue
            yield replace(posting, url=url, source=source.key, external_id=posting_key(url))
        except (AttributeError, TypeError, ValueError):
            continue


def _html_detail(page, url, source):
    title = " ".join("".join(page.heading).split())
    description = "\n".join(page.body)[:25_000]
    if not (_detail_url(url) and JOB_SIGNALS.search(title) and len(title) <= 180 and len(description) >= 80):
        return None
    if INACTIVE.search(description[:1500]) or not re.search(
            r"\b(?:responsibilities|qualifications|requirements|apply now|apply for this role|about the role)\b", description, re.I):
        return None
    context = " ".join(page.body[:6])[:190]
    places = [match[0] for match in re.finditer(r"\b(?:remote|hybrid|on[- ]site)\b", context, re.I)]
    for pattern in (INDIA, FOREIGN, GLOBAL):
        places.extend(match[0] for match in pattern.finditer(context) if match[0] != "us")
    employment = re.search(r"\b(?:internship|full[- ]time|part[- ]time|contract)\b", context, re.I)
    return Posting(title, source.company, url, " / ".join(dict.fromkeys(places)), description, source.key,
                   posting_key(url), job_type=job_kind(title, employment[0] if employment else "")).validated()


def _sitemap_pages(site, root):
    maps = site.robots.site_maps() or [urljoin(root, "/sitemap.xml")]
    pending = list(maps[:3])
    visited = set()
    links = []
    while pending and len(visited) < 3 and site.remaining > 1:
        try:
            url = validate_career_url(urljoin(root, pending.pop(0)))
            if urlsplit(url).hostname != site.host or url in visited:
                continue
            visited.add(url)
            _, xml = site.get(url)
            if re.search(r"<!\s*(?:DOCTYPE|ENTITY)", xml, re.I):
                continue
            doc = ElementTree.fromstring(xml)
            for entry in doc:
                location = entry.findtext("{*}loc")
                if not location:
                    continue
                if entry.tag.split("}")[-1] == "sitemap" and len(pending) < 8:
                    pending.append(location.strip())
                elif _detail_url(location) and len(links) < MAX_LINKS:
                    links.append(location.strip())
        except (SourceError, ElementTree.ParseError, ValueError):
            continue
    return links


def fetch_career_page(source):
    root = validate_career_url(source.token)
    site = _Site(root)
    root, text = site.get(root)
    page = _Page(text)
    postings = {}
    boards = {}
    candidates = {}
    errors = 0

    def collect(parsed, url):
        structured = list(_structured(parsed, url, source))
        if not structured and (detail := _html_detail(parsed, url, source)):
            structured.append(detail)
        for posting in structured:
            if len(postings) < MAX_POSTINGS:
                postings.setdefault(posting.identity, posting)

    def enqueue(links):
        for href in links:
            try:
                url = validate_career_url(urljoin(root, href))
                if urlsplit(url).hostname == site.host:
                    if url != root and _detail_url(url) and posting_key(url) not in postings:
                        candidates.setdefault(posting_key(url), url)
                elif board := _official_board(url, source.company):
                    boards.setdefault(board.key, board)
            except ValueError:
                continue

    collect(page, root)
    enqueue(page.links)
    if not candidates and not postings and not boards:
        enqueue(_sitemap_pages(site, root))
    prioritized = sorted(candidates.values(), key=lambda url: not EARLY_ROLE.search(url))
    for url in prioritized:
        if site.remaining <= 0 or time.monotonic() >= site.deadline or len(postings) >= MAX_POSTINGS:
            break
        try:
            detail_url, detail_text = site.get(url)
            collect(_Page(detail_text), detail_url)
        except (SourceError, ValueError):
            errors += 1
    message = f"Career page found {len(postings)} postings. Sightings only."
    if boards:
        board = next(iter(boards.values()))
        message += f" Add the {PROVIDERS[board.provider]} board with token {board.token} for direct scans."
    if errors:
        message += f" Could not verify {errors} detail pages."
    if not site.remaining or time.monotonic() >= site.deadline or len(postings) >= MAX_POSTINGS:
        message += " Reached the scan limit."
    return Scan(list(postings.values()), False, message)
