"""Public Keka and Workday employer boards."""

import json
import re
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import unquote
from urllib.request import Request

from .discovery import Scan, _collect, _strings
from .greenhouse import MAX_RESPONSE, SourceError, _description, fetch_bytes, fetch_payload, urlopen
from .models import PROVIDER_UUID, Posting, job_kind


KEKA_IDENTIFIER = re.compile(rf"/ats/documents/({PROVIDER_UUID})/careerportal/", re.I)
WORKDAY_PAGE_SIZE = 20
WORKDAY_MAX_PAGES = 12


def _keka_posting(source, row):
    posting_id = str(row["id"])
    if not re.fullmatch(r"[0-9]+", posting_id):
        raise ValueError("Missing Keka posting ID.")
    places = []
    for location in row.get("jobLocations") or []:
        country = location.get("countryName") or location.get("countryCode") or ""
        if country.upper() in {"IN", "IND"}:
            country = "India"
        places.append(_strings([location.get("name"), location.get("city"), location.get("state"), country]))
    description = _description(row.get("description") or row.get("excerpt") or "")
    experience = (row.get("experience") or "").strip()
    if experience:
        description = f"Experience: {experience}\n{description}"[:100_000]
    return Posting(
        row["title"], source.company, f"https://{source.token}.keka.com/careers/jobdetails/{posting_id}",
        _strings(places), description, source.key, posting_id, row.get("publishedOn") or "",
        job_type=job_kind(row["title"]),
    )


def fetch_keka(source):
    host = f"{source.token}.keka.com"
    page = fetch_bytes(f"https://{host}/careers", host, "text/html").decode("utf-8", errors="replace")
    ids = set(KEKA_IDENTIFIER.findall(page))
    if len(ids) != 1:
        raise SourceError("Keka did not identify a unique employer careers feed.")
    data = fetch_payload(f"https://{host}/careers/api/embedjobs/default/active/{ids.pop()}", host)
    return _collect(data, lambda row: _keka_posting(source, row))


def _workday_page(host, site, offset):
    tenant = host.split(".", 1)[0]
    url = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
    query = {"appliedFacets": {}, "searchText": "", "limit": WORKDAY_PAGE_SIZE, "offset": offset}
    request = Request(
        url, data=json.dumps(query).encode(),
        headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "PersonalJobSearch/0.1"},
    )
    try:
        with urlopen(request, timeout=15) as response:
            if response.geturl() != url:
                raise SourceError("Workday redirected away from the selected employer feed.")
            body = response.read(MAX_RESPONSE + 1)
        if len(body) > MAX_RESPONSE:
            raise SourceError("The Workday response exceeded the import size limit.")
        page = json.loads(body)
    except HTTPError as error:
        raise SourceError(f"Workday returned HTTP {error.code}. Check the board or try again later.") from error
    except (ValueError, OSError, HTTPException) as error:
        raise SourceError("Could not read the public Workday job list.") from error
    if not isinstance(page, dict) or not isinstance(page.get("jobPostings"), list):
        raise SourceError("Workday returned an unexpected job list.")
    return page


def _workday_posting(source, row):
    board, site = source.token.split(":")
    path = row["externalPath"]
    decoded = unquote(path)
    if (not path.startswith("/job/") or re.search(r"[?#\\\x00-\x1f]", decoded)
            or any(part in {"", ".", ".."} for part in decoded[1:].split("/"))):
        raise ValueError("Invalid Workday posting path.")
    slug = path.rsplit("/", 1)[1]
    # Workday can change title and location slugs while keeping the final requisition key.
    suffix = slug.rpartition("_")[2]
    identity = suffix if re.fullmatch(r"[a-zA-Z0-9-]*\d[a-zA-Z0-9-]*", suffix) else path
    # Some sites append a publication number to the requisition in the URL.
    for value in row.get("bulletFields") or ():
        if (isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9-]*\d[a-zA-Z0-9-]*", value)
                and re.fullmatch(re.escape(value) + r"-\d+", suffix)):
            identity = value
            break
    location = row.get("locationsText") or ""
    additional = row.get("additionalLocations") or []
    if not isinstance(additional, list):
        raise ValueError("Invalid Workday locations.")
    places = _strings([row.get("location"), *additional])
    if re.fullmatch(r"\d+ locations?", location, re.I):
        location = places or "Multiple locations"
    elif places:
        location = _strings([location, places])
    return Posting(
        row["title"], source.company, f"https://{board}.myworkdayjobs.com/{site}{path}",
        location, _description(row.get("jobDescription") or ""), source.key, identity,
        job_type=job_kind(row["title"]),
    )


def fetch_workday(source):
    board, site = source.token.split(":")
    host = f"{board}.myworkdayjobs.com"
    postings = []
    seen = set()
    for number in range(WORKDAY_MAX_PAGES):
        try:
            page = _workday_page(host, site, len(postings))
        except SourceError as error:
            if postings:
                return Scan(postings, False, str(error))
            raise
        rows = page["jobPostings"]
        total = page.get("total")
        if number == 0:
            expected = total
            if not rows and type(expected) is int and expected == 0:
                return Scan([], message="Workday confirmed zero postings.", confirmed_empty=True)
        normalized = _collect(rows, lambda row: _workday_posting(source, row))
        for posting in normalized.postings:
            if posting.external_id in seen:
                return Scan(postings, False, "Workday repeated a posting across pages.")
            seen.add(posting.external_id)
            postings.append(posting)
        if not normalized.complete:
            return Scan(postings, False, normalized.message)
        # The public list often reports zero on later pages even while returning postings.
        if (type(expected) is not int or expected < len(postings) or len(rows) > WORKDAY_PAGE_SIZE
                or total is not None and (type(total) is not int or total not in {0, expected})):
            return Scan(postings, False, "Workday's listing total is missing or inconsistent.")
        if len(postings) == expected:
            return Scan(postings)
        if len(rows) < WORKDAY_PAGE_SIZE:
            return Scan(postings, False, "Workday ended the list before the reported total.")
    return Scan(postings, False, "Reached the Workday page limit before the board ended.",
                baseline_ready=True)
