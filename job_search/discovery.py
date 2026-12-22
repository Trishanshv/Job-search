from dataclasses import dataclass
from datetime import datetime, timezone
import re
from urllib.parse import urlencode, urlsplit

from .greenhouse import BOARD_HOST, SourceError, _description, fetch_payload, normalize_board
from .models import Posting, job_kind


PROVIDERS = {"greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby",
             "smartrecruiters": "SmartRecruiters", "personio": "Personio", "workable": "Workable",
             "keka": "Keka", "workday": "Workday", "careerpage": "Employer career page"}
BOARD_LINK_HOSTS = {
    "greenhouse": {"boards.greenhouse.io", "job-boards.greenhouse.io"},
    "lever": {"jobs.lever.co", "jobs.eu.lever.co"},
    "ashby": {"jobs.ashbyhq.com"},
    "smartrecruiters": {"careers.smartrecruiters.com", "jobs.smartrecruiters.com"},
    "personio": set(),
    "workable": {"apply.workable.com"},
}
PERSONIO_HOST = re.compile(r"([a-z0-9-]+)\.jobs\.personio\.(de|com)", re.I)
TENANT_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
KEKA_HOST = re.compile(rf"({TENANT_LABEL})\.keka\.com", re.I | re.ASCII)
WORKDAY_HOST = re.compile(rf"({TENANT_LABEL}\.wd\d{{1,3}})\.myworkdayjobs\.com", re.I | re.ASCII)
WORKDAY_SITE = r"[a-zA-Z0-9_-]{1,100}"
STARTER_SOURCES = (
    ("greenhouse", "sigmoid", "Sigmoid"), ("greenhouse", "groww", "Groww"),
    ("greenhouse", "razorpaysoftwareprivatelimited", "Razorpay"),
    ("greenhouse", "gravitonresearchcapital", "Graviton Research Capital"),
    ("lever", "hevodata", "Hevo Data"), ("lever", "cred", "CRED"), ("lever", "zeta", "Zeta"),
    ("ashby", "bolna", "Bolna"), ("ashby", "perplexity", "Perplexity"),
    ("smartrecruiters", "Freshworks", "Freshworks"), ("personio", "cuculus-gmbh", "Cuculus"),
    ("workable", "richpanel-1", "Richpanel"), ("workable", "bestex-research", "BestEx Research"),
    ("greenhouse", "rubrik", "Rubrik"), ("greenhouse", "hackerrank", "HackerRank"),
    ("greenhouse", "druva", "Druva"), ("lever", "drivetrain", "Drivetrain"),
    ("lever", "meesho", "Meesho"), ("lever", "coupa", "Coupa"),
    ("keka", "coditude", "Coditude"), ("keka", "10decoders", "10decoders"),
    ("keka", "credhive", "CredHive"), ("keka", "pointo", "Pointo"),
    ("keka", "attero", "Attero"), ("keka", "comprinno", "Comprinno"),
    ("keka", "tvsnext", "TVS Next"), ("keka", "eovdigital", "EOV Digital"),
    ("keka", "21kschool", "21K School"), ("workday", "genpact.wd108:campussite", "Genpact Campus"),
    ("careerpage", "https://predikt.in/careers/", "Predikt"),
    ("careerpage", "https://careers.kubenine.com/", "KubeNine"),
)


@dataclass(frozen=True, slots=True)
class Source:
    provider: str
    token: str
    company: str

    @property
    def key(self):
        return f"{self.provider}:{self.token}"

    def validated(self):
        token, company = self.token.strip(), self.company.strip()
        provider = self.provider
        if not company or len(company) > 160:
            raise ValueError("Enter an employer name up to 160 characters.")
        if provider == "careerpage":
            from .career_pages import validate_career_url
            return Source(provider, validate_career_url(token), company)
        if "://" in token:
            url = urlsplit(token)
            personio = PERSONIO_HOST.fullmatch(url.netloc)
            workday = WORKDAY_HOST.fullmatch(url.netloc)
            keka = KEKA_HOST.fullmatch(url.netloc)
            if url.scheme != "https":
                raise ValueError("Use an official HTTPS job board link.")
            if provider == "auto":
                provider = next((name for name, match in (
                    ("personio", personio), ("workday", workday), ("keka", keka),
                ) if match), "")
                if not provider:
                    provider = next((name for name, hosts in BOARD_LINK_HOSTS.items()
                                     if url.netloc.lower() in hosts), "")
            if provider == "workday" and workday:
                path = re.fullmatch(rf"/(?:[a-z]{{2}}-[A-Z]{{2}}/)?({WORKDAY_SITE})(?:/job/.+)?/?", url.path)
                if not path:
                    raise ValueError("Use the public Workday career site or a posting on that site.")
                token = f"{workday[1].lower()}:{path[1]}"
            elif provider == "keka" and keka:
                if not re.fullmatch(r"/careers(?:/jobdetails/\d+)?/?", url.path, re.I | re.ASCII):
                    raise ValueError("Use the employer's Keka careers page or a public job link.")
                token = keka[1].lower()
            elif provider == "personio" and personio:
                token = personio[1].lower() + (":com" if personio[2].lower() == "com" else "")
            elif (url.netloc.lower() not in BOARD_LINK_HOSTS.get(provider, set())
                    or not url.path.strip("/") or url.path.strip("/").split("/")[0] == "j"):
                raise ValueError("Use an official job board link for the selected provider.")
            else:
                token = url.path.strip("/").split("/")[0]
                if url.hostname == "jobs.eu.lever.co":
                    token = "eu:" + token
        if provider not in PROVIDERS:
            raise ValueError("Choose a supported provider, or paste an official board link to detect it.")
        pattern = {
            "lever": r"(?:eu:)?[\w-]{1,100}", "personio": r"[a-zA-Z0-9-]{1,100}(?::com)?",
            "keka": TENANT_LABEL, "workday": rf"{TENANT_LABEL}\.wd\d{{1,3}}:{WORKDAY_SITE}",
        }.get(provider, r"[\w-]{1,100}")
        if provider == "keka":
            token = token.lower()
            if token in {"www", "app", "api", "login", "support"}:
                raise ValueError("Use an employer's Keka tenant.")
        if not re.fullmatch(pattern, token, flags=re.ASCII):
            raise ValueError("Enter an employer name and a valid board name or board link.")
        if provider == "workday":
            site = token.split(":")[1]
            if re.fullmatch(r"[a-z]{2}-[A-Z]{2}", site) or site.casefold() in {"wday", "job", "login"}:
                raise ValueError("Use the public Workday career site or a posting on that site.")
        return Source(provider, token, company)


@dataclass(frozen=True, slots=True)
class Scan:
    postings: list[Posting]
    complete: bool = True
    message: str = ""
    unlisted_ids: tuple[str, ...] = ()
    confirmed_empty: bool = False
    baseline_ready: bool = False


def _strings(values):
    return " / ".join(dict.fromkeys(value.strip() for value in values if isinstance(value, str) and value.strip()))


def _collect(rows, parse, *, unlisted=()):
    if not isinstance(rows, list):
        raise SourceError("The provider returned an unexpected job list.")
    postings = []
    ids = set()
    rejected = 0
    for row in rows:
        try:
            posting = parse(row).validated()
            if not posting.external_id or not posting.url or posting.external_id in ids:
                raise ValueError("Missing or repeated posting identity.")
            ids.add(posting.external_id)
            postings.append(posting)
        except (AttributeError, KeyError, OverflowError, OSError, TypeError, ValueError):
            rejected += 1
    if rejected:
        return Scan(postings, False, f"Unable to verify {rejected} returned rows.", unlisted)
    if not postings:
        return Scan([], False, "The board returned no visible postings.", unlisted)
    return Scan(postings, unlisted_ids=unlisted)


def normalize_lever(token, company, payload):
    source = Source("lever", token, company).validated()

    def parse(row):
        categories = row.get("categories") or {}
        country = row.get("country") or ""
        country = "India" if country.upper() == "IN" else country
        location = _strings([categories.get("location"), *(categories.get("allLocations") or []), country])
        if row.get("workplaceType") == "remote":
            location = _strings(["Remote", location])
        parts = [row.get("descriptionPlain") or row.get("description") or "",
                 row.get("additionalPlain") or row.get("additional") or ""]
        parts.extend(item.get("content") or "" for item in row.get("lists", []))
        created = row.get("createdAt")
        posted_at = datetime.fromtimestamp(created / 1000, timezone.utc).isoformat() if isinstance(created, (int, float)) else ""
        return Posting(row["text"], source.company, row.get("hostedUrl") or row["applyUrl"],
                       location, _description("\n".join(parts)), source.key, row["id"], posted_at,
                       job_type=job_kind(row["text"], categories.get("commitment") or ""))

    return _collect(payload, parse)


def normalize_ashby(token, company, payload):
    source = Source("ashby", token, company).validated()
    if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
        raise SourceError("Ashby returned an unexpected job list.")
    rows, unlisted = [], []
    invalid_unlisted = False
    for row in payload["jobs"]:
        if isinstance(row, dict) and row.get("isListed") is False:
            try:
                identity = ashby_id(row.get("jobUrl") or row.get("applyUrl") or "", row.get("id"))
                if not identity:
                    raise ValueError("Unlisted posting is missing an identity.")
                unlisted.append(identity)
            except (AttributeError, TypeError, ValueError):
                invalid_unlisted = True
        else:
            rows.append(row)

    def parse(row):
        url = row.get("jobUrl") or row["applyUrl"]
        locations = [(row.get("location"), row.get("address"))]
        locations.extend((entry.get("location"), entry.get("address"))
                         for entry in row.get("secondaryLocations", []))
        reported = [_strings([name, ((address or {}).get("postalAddress") or address or {}).get("addressCountry")])
                    for name, address in locations]
        if row.get("isRemote") is True or row.get("workplaceType") == "Remote":
            reported.insert(0, "Remote")
        return Posting(row["title"], source.company, url, _strings(reported),
                       (row.get("descriptionPlain") or "")[:100_000], source.key,
                       ashby_id(url, row.get("id")), row.get("publishedAt") or "",
                       job_type=job_kind(row["title"], row.get("employmentType") or ""))

    scan = _collect(rows, parse, unlisted=tuple(unlisted))
    if invalid_unlisted:
        return Scan(scan.postings, False, "An unlisted posting had no verifiable identity.", scan.unlisted_ids)
    return scan


def ashby_id(url, external_id):
    parts = urlsplit(url).path.rstrip("/").split("/")
    return str(external_id or (parts[-2] if len(parts) > 1 and parts[-1] == "application" else parts[-1]))


def fetch_source(source: Source) -> Scan:
    source = source.validated()
    if source.provider == "careerpage":
        from .career_pages import fetch_career_page
        return fetch_career_page(source)
    if source.provider in {"workday", "keka"}:
        from .employers import fetch_keka, fetch_workday
        return fetch_workday(source) if source.provider == "workday" else fetch_keka(source)
    if source.provider == "greenhouse":
        url = f"https://{BOARD_HOST}/v1/boards/{source.token}/jobs?content=true"
        payload = fetch_payload(url, BOARD_HOST)
        jobs = normalize_board(source.token, source.company, payload)
        metadata = payload.get("meta")
        if metadata is not None and not isinstance(metadata, dict):
            return Scan(jobs, False, "The board's reported total could not be read.")
        total = (metadata or {}).get("total")
        confirmed_empty = not jobs and type(total) is int and total == 0
        complete = confirmed_empty or (
            bool(jobs) and (total is None or type(total) is int and total == len(jobs))
            and len({job.external_id for job in jobs}) == len(jobs)
        )
        message = "The provider confirmed zero postings." if confirmed_empty else (
            "" if complete else "The board returned an empty or incomplete list."
        )
        return Scan(jobs, complete, message, confirmed_empty=confirmed_empty)
    if source.provider == "ashby":
        host = "api.ashbyhq.com"
        data = fetch_payload(f"https://{host}/posting-api/job-board/{source.token}", host)
        return normalize_ashby(source.token, source.company, data)
    if source.provider != "lever":
        from .coverage import fetch_employer
        return fetch_employer(source)
    region, _, token = source.token.rpartition(":")
    host = "api.eu.lever.co" if region == "eu" else "api.lever.co"
    size, maximum_pages = 100, 12
    postings = []
    seen = set()
    for number in range(maximum_pages):
        params = urlencode({"mode": "json", "skip": number * size, "limit": size})
        data = fetch_payload(f"https://{host}/v0/postings/{token}?{params}", host)
        page = normalize_lever(source.token, source.company, data)
        for posting in page.postings:
            if posting.external_id in seen:
                return Scan(postings, False, "The provider repeated a posting across pages.")
            seen.add(posting.external_id)
            postings.append(posting)
        if not page.complete and data:
            return Scan(postings, False, page.message)
        if len(data) < size:
            return Scan(postings, bool(postings), "" if postings else page.message)
    return Scan(postings, False, "Reached the page limit before the board ended.")
