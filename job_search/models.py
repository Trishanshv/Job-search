from dataclasses import dataclass, replace
from hashlib import sha256
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


STAGES = {
    "new": "New",
    "saved": "Saved",
    "preparing": "Preparing",
    "applied": "Applied",
    "assessment": "Assessment",
    "interview": "Interview",
    "offer": "Offer",
    "rejected": "Rejected",
    "withdrawn": "Withdrawn",
}
APPLICATION_STAGES = tuple(STAGES)[3:]
JOB_TYPES = {
    "internship": "Internship", "full-time": "Full-time", "part-time": "Part-time",
    "contract": "Contract", "unknown": "Type unknown",
}
FIT_LABELS = {"match": "Match", "review": "Review", "exclude": "Outside preferences"}
PROVIDER_UUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"


def job_kind(title: str, employment: str = "") -> str:
    normalized = re.sub(r"[^a-z]", "", employment.casefold())
    if normalized in {"intern", "internship"} or re.search(r"\binterns?(?:hip)?\b", title, re.I):
        return "internship"
    if normalized.startswith("contract"):
        return "contract"
    return {"fulltime": "full-time", "parttime": "part-time", "permanent": "full-time"}.get(normalized, "unknown")


def official_application_key(parts) -> str | None:
    host = parts.hostname
    standard = {"http": 80, "https": 443}
    if parts.scheme not in standard or parts.username is not None or parts.port not in {None, standard[parts.scheme]}:
        return None
    if host in {"jobs.lever.co", "jobs.eu.lever.co"}:
        provider, suffix = "lever", "apply"
    elif host == "jobs.ashbyhq.com":
        provider, suffix = "ashby", "application"
    else:
        return None
    if match := re.fullmatch(rf"/([\w-]+)/({PROVIDER_UUID})(?:/{suffix})?/?", parts.path, re.ASCII):
        return f"{provider}:{host}:{match[1].casefold()}:{match[2].lower()}"
    return None


def posting_key(url: str) -> str:
    if not url or any(character.isspace() or ord(character) < 32 for character in url):
        raise ValueError("Enter a valid job posting URL.")
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None:
        raise ValueError("Enter an HTTP or HTTPS job posting URL without credentials.")
    port = parts.port
    if provider_key := official_application_key(parts):
        return provider_key
    params = [(name, value) for name, value in parse_qsl(parts.query, keep_blank_values=True)
              if not name.lower().startswith("utm_") and name.lower() != "gh_src"]
    greenhouse_id = next((value for name, value in params if name == "gh_jid" and value.isdecimal()), "")
    host = parts.hostname.lower()
    if host == "boards.greenhouse.io" or host == "job-boards.greenhouse.io":
        match = re.search(r"/jobs/(\d+)(?:/|$)", parts.path)
        if match:
            greenhouse_id = match.group(1)
    if greenhouse_id:
        return "greenhouse:" + greenhouse_id
    if host in {"linkedin.com", "www.linkedin.com", "in.linkedin.com"}:
        linked = re.fullmatch(r"/jobs/view/(?:[\w-]+-)?(\d+)/?", parts.path)
        if linked:
            return "linkedin:" + linked[1]
    if host in {"indeed.com", "www.indeed.com", "in.indeed.com"} and parts.path == "/viewjob":
        indeed_id = next((value for name, value in params if name == "jk" and re.fullmatch(r"[\w-]+", value)), "")
        if indeed_id:
            return "indeed:" + indeed_id
    authority = f"[{host}]" if ":" in host else host
    default_port = 443 if parts.scheme == "https" else 80
    if port is not None and port != default_port:
        authority += f":{port}"
    fragment = parts.fragment if parts.fragment.startswith(("/", "!/")) or "?" in parts.fragment else ""
    return urlunsplit(("https", authority, parts.path.rstrip("/"), urlencode(sorted(params)), fragment))


@dataclass(frozen=True, slots=True)
class Posting:
    title: str
    company: str
    url: str
    location: str = ""
    description: str = ""
    source: str = "manual"
    external_id: str = ""
    posted_at: str = ""
    deadline: str = ""
    job_type: str = "unknown"

    @property
    def identity(self) -> str:
        if self.url:
            return posting_key(self.url)
        fields = [self.company, self.title, self.location, self.description]
        normalized = "\x00".join(" ".join(field.casefold().split()) for field in fields)
        return "description:" + sha256(normalized.encode()).hexdigest()

    def validated(self) -> "Posting":
        if not all(isinstance(value, str) for value in (
                self.title, self.company, self.url, self.location, self.description, self.source,
                self.external_id, self.posted_at, self.deadline, self.job_type)):
            raise ValueError("Expected text fields in the posting.")
        title, company, url, location = (value.strip() for value in
                                        (self.title, self.company, self.url, self.location))
        if not title or not company:
            raise ValueError("A job title and company are required.")
        if len(title) > 240 or len(company) > 160 or len(location) > 240:
            raise ValueError("Shorten the title, company or location.")
        if len(url) > 4096 or len(self.description) > 100_000:
            raise ValueError("The job URL or description is too long.")
        if self.job_type not in JOB_TYPES:
            raise ValueError("Choose a supported job type.")
        if url:
            posting_key(url)
        elif not self.description.strip():
            raise ValueError("Provide a posting URL or paste the job description.")
        return replace(self, title=title, company=company, url=url, location=location,
                       job_type=job_kind(title) if self.job_type == "unknown" else self.job_type,
                       description=self.description.strip())
