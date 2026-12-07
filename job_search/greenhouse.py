import html
from html.parser import HTMLParser
import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .models import Posting


MAX_RESPONSE = 12 * 1024 * 1024
BOARD_HOST = "boards-api.greenhouse.io"


class SourceError(RuntimeError):
    """The provider could not return a complete board."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


urlopen = build_opener(NoRedirect()).open


class PostingText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = False

    def handle_starttag(self, tag, attrs):
        if tag in {"style", "script"}:
            self.hidden = True
        elif tag in {"p", "div", "br", "li", "h1", "h2", "h3", "h4"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"style", "script"}:
            self.hidden = False
        elif tag in {"p", "div", "li", "h1", "h2", "h3", "h4"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _description(content: str) -> str:
    parser = PostingText()
    parser.feed(html.unescape(content) if "<" not in content else content)
    return re.sub(r"\n{3,}", "\n\n", "".join(parser.parts)).strip()[:100_000]


def _board_details(token: str, company: str) -> tuple[str, str]:
    token, company = token.strip(), company.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", token):
        raise ValueError("Enter the Greenhouse board name, such as the name after job-boards.greenhouse.io/.")
    if not company or len(company) > 160:
        raise ValueError("Enter the employer name, up to 160 characters.")
    return token, company


def normalize_board(token: str, company: str, payload: dict) -> list[Posting]:
    token, company = _board_details(token, company)
    if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
        raise SourceError("Greenhouse returned an unexpected job list.")
    postings = []
    try:
        for row in payload["jobs"]:
            location = (row.get("location") or {}).get("name") or ""
            job_id = str(row["id"])
            if not job_id.isdecimal() or not row["absolute_url"]:
                raise ValueError("Missing a stable job identity.")
            postings.append(Posting(
                title=row["title"], company=company, url=row["absolute_url"], location=location,
                description=_description(row.get("content") or ""), source=f"greenhouse:{token}",
                external_id=job_id, posted_at=row.get("first_published") or "",
                deadline=row.get("application_deadline") or "",
            ).validated())
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise SourceError("Greenhouse returned a malformed posting. No jobs were imported.") from error
    return postings


def fetch_bytes(url: str, host: str, accept: str = "application/json"):
    request = Request(url, headers={"Accept": accept, "User-Agent": "PersonalJobSearch/0.1"})
    try:
        with urlopen(request, timeout=15) as response:
            if not response.geturl().startswith(f"https://{host}/"):
                raise SourceError("The source redirected to an unexpected host.")
            body = response.read(MAX_RESPONSE + 1)
        if len(body) > MAX_RESPONSE:
            raise SourceError("The response exceeded the import size limit.")
        return body
    except HTTPError as error:
        raise SourceError(f"The source returned HTTP {error.code}. Check the board name or try again.") from error
    except (URLError, TimeoutError, OSError) as error:
        raise SourceError("Could not load this source. Check the board name or try again.") from error


def fetch_payload(url: str, host: str):
    try:
        return json.loads(fetch_bytes(url, host))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise SourceError("The source returned invalid JSON.") from error


def fetch_board(token: str, company: str) -> list[Posting]:
    token, company = _board_details(token, company)
    url = f"https://{BOARD_HOST}/v1/boards/{token}/jobs?content=true"
    return normalize_board(token, company, fetch_payload(url, BOARD_HOST))
