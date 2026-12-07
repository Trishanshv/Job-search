from datetime import datetime, timezone
from email import policy
from email.parser import Parser
from html.parser import HTMLParser
import json
import re
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from xml.etree import ElementTree

from .discovery import Scan, Source, _collect, _strings
from .greenhouse import SourceError, _description, fetch_bytes, fetch_payload
from .models import Posting, job_kind, posting_key


def normalize_smartrecruiters(token, company, payload):
    source = Source("smartrecruiters", token, company).validated()
    if not isinstance(payload, dict):
        raise SourceError("SmartRecruiters returned an unexpected job list.")

    def parse(row):
        location = row.get("location") or {}
        title = row["name"]
        workplace = "Remote" if location.get("remote") is True else ""
        country = location.get("country") or ""
        place = _strings([workplace, location.get("city"), location.get("region"),
                          "India" if country.upper() in {"IN", "IND"} else country])
        kind = (row.get("typeOfEmployment") or {}).get("label") or ""
        ad = row.get("jobAd") or {}
        description = " ".join(section.get("text") or "" for section in (ad.get("sections") or ad).values()
                               if isinstance(section, dict))
        url = row.get("postingUrl") or row.get("jobAdUrl") or f"https://jobs.smartrecruiters.com/{source.token}/{row['id']}"
        return Posting(title, source.company, url, place,
                       _description(description), source.key, str(row["id"]), row.get("releasedDate") or "",
                       job_type=job_kind(title, kind))

    rows = payload.get("content")
    scan = _collect(rows, parse)
    if scan.complete and payload.get("totalFound") != len(rows):
        return Scan(scan.postings, False, "The provider reported additional or unverified pages.")
    return scan


def normalize_personio(token, company, xml_bytes):
    source = Source("personio", token, company).validated()
    host = _personio_host(source.token)
    if re.search(br"<!\s*(?:DOCTYPE|ENTITY)", xml_bytes, re.I):
        raise SourceError("Personio returned XML containing a document type declaration.")
    try:
        root = ElementTree.fromstring(xml_bytes)
    except ElementTree.ParseError as error:
        raise SourceError("Personio returned invalid XML.") from error
    if root.tag != "workzag-jobs":
        raise SourceError("Personio returned an unexpected job feed.")

    def parse(row):
        title = row.findtext("name") or ""
        identity = (row.findtext("id") or "").strip()
        if not identity.isdecimal():
            raise ValueError("Missing Personio posting ID.")
        location = _strings([row.findtext("office"), *(node.text for node in row.findall("additionalOffices/office"))])
        description = "\n".join(node.text or "" for node in row.findall("jobDescriptions/jobDescription/value"))
        description = description or row.findtext("jobDescriptionCombined") or ""
        employment = row.findtext("employmentType") or row.findtext("schedule") or ""
        return Posting(title, source.company, f"https://{host}/job/{identity}", location, _description(description),
                       source.key, identity, row.findtext("createdAt") or "", job_type=job_kind(title, employment))

    return _collect(root.findall("position"), parse)


def _personio_host(token):
    name, _, domain = token.partition(":")
    return f"{name}.jobs.personio.{domain or 'de'}"


def normalize_workable(token, company, payload):
    source = Source("workable", token, company).validated()
    if not isinstance(payload, dict):
        raise SourceError("Workable returned an unexpected job list.")

    def place(row):
        all_places = [_strings([item.get("city"), item.get("region"), item.get("country")])
                      for item in row.get("locations", []) if not item.get("hidden")]
        primary = _strings([row.get("city"), row.get("state"), row.get("country")])
        text = row.get("location")
        return [text if isinstance(text, str) else "", primary, *all_places]

    def parse(entry):
        row, reported_places = entry
        title = row.get("title") or row["full_title"]
        location = _strings([*reported_places, "Remote" if row.get("remote") is True
                             or row.get("telecommuting") is True else ""])
        identity = row.get("shortcode") or row.get("code") or ""
        url = row.get("url") or row.get("shortlink") or (
            f"https://apply.workable.com/{source.token}/j/{identity}/" if identity else "")
        return Posting(title, source.company, urljoin("https://apply.workable.com/", url) if url else "",
                       location, _description(row.get("description") or ""), source.key, str(identity),
                       row.get("published_on") or row.get("published") or "",
                       job_type=job_kind(title, row.get("employment_type") or row.get("type") or ""))

    if not isinstance(payload.get("jobs"), list):
        raise SourceError("Workable returned an unexpected job list.")
    grouped = {}
    invalid = []
    for row in payload["jobs"]:
        try:
            key = row.get("shortcode") or row.get("code")
            if not isinstance(key, str) or not key:
                raise ValueError("Missing Workable ID.")
            locations = place(row)
            if key in grouped:
                grouped[key][1].extend(locations)
            else:
                grouped[key] = (row, locations)
        except (AttributeError, TypeError, ValueError):
            invalid.append(None)
    scan = _collect([*grouped.values(), *invalid], parse)
    return Scan(scan.postings, False, scan.message or "Workable's public listing is used for sightings only.")


def fetch_employer(source):
    if source.provider == "personio":
        host = _personio_host(source.token)
        return normalize_personio(source.token, source.company,
                                  fetch_bytes(f"https://{host}/xml", host, "application/xml"))
    if source.provider == "workable":
        host = "apply.workable.com"
        return normalize_workable(source.token, source.company,
                                  fetch_payload(f"https://{host}/api/v1/widget/accounts/{source.token}?details=true", host))
    host = "api.smartrecruiters.com"
    base = f"https://{host}/v1/companies/{source.token}/postings"
    listings = []
    total = None
    for offset in range(0, 500, 100):
        params = urlencode({"limit": 100, "offset": offset, "destination": "PUBLIC"})
        try:
            page = fetch_payload(f"{base}?{params}", host)
        except SourceError as error:
            if not listings:
                raise
            prior = normalize_smartrecruiters(source.token, source.company, {"content": listings, "totalFound": total})
            return Scan(prior.postings, False, str(error))
        rows = page.get("content") if isinstance(page, dict) else None
        reported = page.get("totalFound") if isinstance(page, dict) else None
        if not isinstance(rows, list) or not isinstance(reported, int) or (total is not None and reported != total):
            prior = normalize_smartrecruiters(source.token, source.company, {"content": listings, "totalFound": total})
            return Scan(prior.postings, False, "SmartRecruiters returned inconsistent page metadata.")
        listings.extend(rows)
        total = reported
        if len(listings) >= total or len(rows) < 100:
            break
    return normalize_smartrecruiters(source.token, source.company, {"content": listings, "totalFound": total})


class JsonLdScripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.chunks = []
        self.active = False

    def handle_starttag(self, tag, attrs):
        self.active = tag == "script" and (dict(attrs).get("type") or "").lower() == "application/ld+json"

    def handle_endtag(self, tag):
        self.active = False

    def handle_data(self, data):
        if self.active:
            try:
                self.chunks.append(json.loads(data))
            except json.JSONDecodeError:
                pass


def _objects(value):
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, list):
            pending.extend(reversed(item))
        elif isinstance(item, dict):
            yield item
            pending.extend(reversed([item[key] for key in ("@graph", "itemListElement", "item") if key in item]))


def import_jsonld(page_url, text):
    posting_key(page_url)
    try:
        values = [json.loads(text)]
    except json.JSONDecodeError:
        parser = JsonLdScripts()
        parser.feed(text)
        values = parser.chunks
    postings = []
    for item in _objects(values):
        types = item.get("@type")
        if types != "JobPosting" and not (isinstance(types, list) and "JobPosting" in types):
            continue
        try:
            postings.append(_jobposting(page_url, item).validated())
        except (AttributeError, TypeError, ValueError) as error:
            raise ValueError("A JobPosting record is missing a valid title, employer or URL.") from error
    if not postings:
        raise ValueError("No JobPosting records were found in the pasted HTML or JSON-LD.")
    if len({item.identity for item in postings}) != len(postings):
        raise ValueError("Several jobs share the same link. Paste each job with its own posting URL.")
    return postings


def _jobposting(page_url, item):
    organization = item.get("hiringOrganization") or {}
    locations = item.get("jobLocation") or []
    locations = [locations] if isinstance(locations, dict) else locations
    places = []
    for location in locations:
        address = location.get("address") or {}
        if isinstance(address, dict):
            country = address.get("addressCountry") or ""
            country = country.get("name") if isinstance(country, dict) else country
            places.extend([address.get("addressLocality"), address.get("addressRegion"),
                           "India" if str(country).upper() in {"IN", "IND"} else country])
    if item.get("jobLocationType") == "TELECOMMUTE":
        places.insert(0, "Remote")
        requirements = item.get("applicantLocationRequirements") or []
        places.extend(entry.get("name") for entry in ([requirements] if isinstance(requirements, dict) else requirements))
    title = item.get("title") or ""
    employment = item.get("employmentType") or ""
    if isinstance(employment, list):
        employment = next((kind for kind in employment if job_kind(title, kind) != "unknown"), "")
    explicit_url = item.get("url") or item.get("mainEntityOfPage") or item.get("@id")
    if isinstance(explicit_url, dict):
        explicit_url = explicit_url.get("@id") or explicit_url.get("url")
    return Posting(title, organization.get("name") or "", urljoin(page_url, explicit_url or page_url),
                   _strings(places), _description(item.get("description") or ""), "jsonld",
                   posted_at=item.get("datePosted") or "", deadline=item.get("validThrough") or "",
                   job_type=job_kind(title, employment))


def jobops_rows(payload):
    if not isinstance(payload, dict):
        raise ValueError("Paste a JobOps jobs API response.")
    output = payload.get("data", payload)
    jobs = output.get("jobs") if isinstance(output, dict) else None
    if not isinstance(jobs, list):
        raise ValueError("The JobOps response has no jobs list.")
    try:
        return [Posting(row["title"], row["employer"], row.get("jobUrl") or row["applicationLink"],
                        row.get("location") or "", _description(row.get("jobDescription") or ""), "jobops",
                        str(row.get("id") or row.get("sourceJobId") or ""), row.get("datePosted") or "",
                        row.get("deadline") or "", job_kind(row["title"], row.get("jobType") or "")).validated()
                for row in jobs]
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise ValueError("One or more JobOps rows are missing a job title, employer or valid link.") from error


class MailLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.urls.append(dict(attrs).get("href", ""))


def board_alert_links(raw_email):
    mail = Parser(policy=policy.default).parsestr(raw_email)
    urls = []
    for part in mail.walk():
        if part.get_content_disposition() == "attachment":
            continue
        if part.get_content_type() not in {"text/plain", "text/html"}:
            continue
        try:
            content = part.get_content()
        except (LookupError, UnicodeError):
            continue
        if part.get_content_type() == "text/html":
            parser = MailLinks()
            parser.feed(content)
            urls.extend(parser.urls)
        else:
            urls.extend(re.findall(r'https://[^\s<>"\)]+', content))
    output = {}
    for url in urls:
        try:
            key = posting_key(url)
            parts = urlsplit(url)
        except ValueError:
            continue
        host, path = parts.hostname, parts.path
        if parts.scheme != "https" or parts.port not in (None, 443):
            continue
        label = ""
        if host in {"www.linkedin.com", "linkedin.com", "in.linkedin.com"} and path.startswith("/jobs/view/"):
            label = "LinkedIn"
        elif host in {"www.indeed.com", "in.indeed.com", "indeed.com"} and (
                path == "/viewjob" and parse_qs(parts.query).get("jk") or path.startswith("/job/")):
            label = "Indeed"
        elif host in {"naukri.com", "www.naukri.com"} and path.startswith("/job-listings-"):
            label = "Naukri"
        elif host in {"wellfound.com", "www.wellfound.com"} and re.match(r"/jobs/\d+", path):
            label = "Wellfound"
        if label:
            output.setdefault(key, (label, url))
    return list(output.values())


def remote_preview():
    host = "himalayas.app"
    query = urlencode({"country": "IN", "seniority": "Entry-level", "ai_training": "hide", "sort": "recent"})
    payload = fetch_payload(f"https://{host}/jobs/api/search?{query}", host)
    if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
        raise SourceError("Himalayas returned an unexpected preview.")
    now = datetime.now(timezone.utc).timestamp()
    rows = []
    for row in payload["jobs"]:
        try:
            expiry = row["expiryDate"]
            url = row["applicationLink"]
            posting_key(url)
            zones = row.get("timezoneRestrictions") or []
            if expiry > now and (not zones or any(zone in (5.5, "UTC+05:30", "+05:30") for zone in zones)):
                rows.append((row["title"], row["companyName"], url))
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    return rows
