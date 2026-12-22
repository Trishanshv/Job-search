from dataclasses import dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher
import re

from .deadlines import deadline_passed
from .models import job_kind


INDIA = re.compile(
    r"\b(?:india|ind|bengaluru|bangalore|pune|hyderabad|mumbai|chennai|delhi|ncr|noida|gurugram|gurgaon|"
    r"kolkata|ahmedabad|surat|vadodara|jaipur|indore|bhopal|chandigarh|mohali|coimbatore|kochi|mysuru|"
    r"lucknow|nagpur|visakhapatnam|bhubaneswar|thiruvananthapuram|assam|karnataka|kerala|telangana|"
    r"maharashtra|tamil nadu|gujarat|haryana|rajasthan|andhra pradesh|uttar pradesh|west bengal|punjab|"
    r"odisha|goa|manipur|imphal)\b", re.I
)
REMOTE = re.compile(r"\b(?:remote(?:ly)?|distributed|work from home|wfh)\b", re.I)
GLOBAL = re.compile(r"\b(?:worldwide|globally remote|remote globally|anywhere in the world)\b", re.I)
FOREIGN = re.compile(r"\b(?:u\.?s\.?a?\.?|united states|u\.?k\.?|united kingdom|canada|europe|emea|"
                     r"australia|singapore|germany)\b", re.I)
ONLY_FOREIGN = re.compile(r"\b(?:u\.?s\.?a?\.?|united states|u\.?k\.?|united kingdom|canada|europe|emea|"
                          r"australia|singapore|germany)\s+only\b", re.I)
REMOTE_REQUIREMENT = re.compile(
    r"\bonly\s+(?:applicants|candidates|people)\s+(?:(?:based|located|living)\s+)?in\s+"
    r"([^!?\n]{1,75}?)\s+(?:may|can|are eligible to)\s+apply\b"
    r"|\b(?:applicants|candidates|you)\s+must\s+(?:be\s+)?(?:based|located|live|reside)\s+in\s+"
    r"((?:(?![.!?](?:\s|$))[^\n]){1,75})", re.I
)
REMOTE_WORLDWIDE = re.compile(r"\b(?:work|working|apply)\b[^.!?\n]{0,50}\b(?:anywhere in the world|worldwide)\b", re.I)
PREFERRED_SECTION = re.compile(
    r"^(?:preferred|optional|desirable)(?:\s+(?:qualifications|skills|experience|requirements))?$|"
    r"^(?:nice[- ]to[- ]haves?|bonus(?: qualifications| skills)?)$", re.I
)
REQUIRED_SECTION = re.compile(
    r"^(?:required(?: qualifications| skills| experience)?|minimum qualifications|mandatory requirements|"
    r"basic qualifications|qualifications|requirements|responsibilities|about (?:the role|us)|what you.ll do)$", re.I
)
EDUCATION_GATE = re.compile(
    r"\b(?:must|required|only)\b[^.!?\n]{0,65}\b(?:ph\.?d\.?|doctorate|graduat(?:ing|e)\s+(?:in|by)\s+20\d{2})\b"
    r"|\b(?:ph\.?d\.?|doctorate)\b[^.!?\n]{0,50}\b(?:required|mandatory)\b", re.I
)
JUNIOR = re.compile(r"\b(?:entry[- ]level|junior|jr|new grad(?:uate)?s?|graduate|trainee|fresher|apprentice|"
                    r"early career|(?:engineer|developer|analyst|sde|swe)[ -](?:i|1))\b", re.I)
SENIOR = re.compile(r"\b(?:senior|sr|staff|principal|lead|head of|manager|director|"
                    r"(?:engineer|developer|analyst|sde|swe)[ -](?:ii|iii|iv|[2-9]))\b", re.I)
YEARS = re.compile(
    r"(?<![\d.])(\d{1,2}(?:\.\d+)?)(?:\s*(?:–|—|-|to)\s*\d{1,2}(?:\.\d+)?)?\s*\+?\s*(?:years?|yrs?\.?)"
    r"(?:\s+of)?\s*(?:(?:relevant|professional|industry|work|commercial|practical|software|engineering|"
    r"hands.on|full.time)\s+){0,3}\s*(?:experience|exp\b|working\b)", re.I
)
EVIDENCE_RULES = (
    ("Graduation", re.compile(r"\b(?:graduat\w*|class of|batch|passing out)\b[^\n.!?]{0,55}\b20\d\d\b"
                              r"|\b20\d\d\b[^\n.!?]{0,25}\b(?:grad\w*|batch)\b", re.I)),
    ("Experience", YEARS),
    ("Duration", re.compile(r"\b\d{1,2}(?:\s*(?:to|[-–])\s*\d{1,2})?[- ]*(?:months?|weeks?)\b", re.I)),
    ("Conversion", re.compile(r"\b(?:PPO|pre[- ]?placement offer|convert\w*|conversion)\b", re.I)),
    ("Pay", re.compile(r"\b(?:stipend|unpaid|CTC|LPA|INR|salary)\b|₹", re.I)),
    ("Work eligibility", re.compile(r"\b(?:visa|sponsorship|work authori[sz]ation|right to work)\b", re.I)),
)


def posting_evidence(description):
    """Short verbatim windows only. A mention is not an eligibility decision."""
    quotes = {}
    for label, pattern in EVIDENCE_RULES:
        match = pattern.search(description or "")
        if not match:
            continue
        left = max(description.rfind("\n", 0, match.start()) + 1, match.start() - 100)
        right = description.find("\n", match.end())
        right = min(right if right >= 0 else len(description), match.end() + 130)
        quotes[label] = description[left:right].strip()
    return quotes


ROLE_GROUPS = {
    "software engineering": r"software|backend|back.end|frontend|front.end|full.stack|sde|swe|"
                            r"developer|devops|site reliability|platform engineer|cloud engineer",
    "ai/ml": r"ai|ml|machine learning|artificial intelligence|llm|nlp|computer vision|deep learning",
    "data": r"data|analytics|business intelligence",
}
OTHER_FUNCTIONS = re.compile(r"\b(?:recruiter|recruitment|sales|marketing|payroll|account executive|"
                             r"business development|customer service)\b", re.I)


@dataclass(frozen=True)
class Assessment:
    status: str
    reason: str


def _targets(text):
    return [value.strip() for value in text.split(",") if value.strip()]


def _word(text):
    return r"(?<!\w)" + r"[\s/-]+".join(re.escape(word) for word in text.split()) + r"(?!\w)"


def _location_status(location, preferences):
    targets = _targets(preferences)
    remote_targets = [target for target in targets if REMOTE.search(target)]
    places = [target for target in targets if target not in remote_targets]
    india_wide = any(target.casefold() in {"india", "anywhere in india"} for target in places)
    remote = bool(REMOTE.search(location) or GLOBAL.search(location))
    if remote and ONLY_FOREIGN.search(location):
        alternatives = [part.strip() for part in location.split(" / ") if INDIA.search(part) and not REMOTE.search(part)]
        return "match" if alternatives and _location_status(" / ".join(alternatives), ", ".join(places)) == "match" else "exclude"
    if remote and GLOBAL.search(location):
        return "match" if remote_targets else "review"
    if india_wide and INDIA.search(location):
        return "match"
    if any(re.search(_word(target), location, re.I) for target in places):
        return "match"
    if remote and remote_targets and INDIA.search(location):
        return "match"
    if remote and FOREIGN.search(location):
        return "exclude"
    if remote or not location or location.casefold() in {"hybrid", "unspecified", "multiple locations"}:
        return "review"
    return "exclude"


def _remote_description_status(description, preferences):
    reported = {match[1] or match[2] for match in REMOTE_REQUIREMENT.finditer(description)}
    if suffix := ONLY_FOREIGN.search(description):
        reported.add(suffix[0].rsplit(" ", 1)[0])
    for country in FOREIGN.finditer(description):
        if re.match(r"\s+(?:applicants|candidates)\s+only\b", description[country.end():], re.I):
            reported.add(country[0])
    if reported:
        statuses = {_location_status("Remote / " + region, preferences) for region in reported}
        return statuses.pop() if len(statuses) == 1 else "review"
    if REMOTE_WORLDWIDE.search(description):
        return _location_status("Remote worldwide", preferences)
    return None


def _required_description(description):
    """Keep optional qualification sections out of mandatory requirement checks."""
    required_lines = []
    preferred = False
    for line in description.splitlines():
        heading = line.strip().lstrip("# ").rstrip(":")
        if PREFERRED_SECTION.fullmatch(heading):
            preferred = True
        elif REQUIRED_SECTION.fullmatch(heading):
            preferred = False
        elif not preferred:
            required_lines.append(line)
    return "\n".join(required_lines)


def remote_source_scope(location, description, preferences):
    """Return explicit India-compatible and incompatible evidence from a board."""
    result = set()
    explicit_foreign = bool(ONLY_FOREIGN.search(location) or (
        REMOTE.search(location) and FOREIGN.search(location) and not INDIA.search(location)
    ))
    if explicit_foreign:
        result.add("exclude")
    elif INDIA.search(location) or GLOBAL.search(location):
        result.add("match")
    described = _remote_description_status(description, preferences)
    if described in {"match", "exclude"}:
        result.add(described)
    return result


def description_priority(description):
    required = _required_description(description)
    return bool(YEARS.search(required) or EDUCATION_GATE.search(required)), len(description)


def assess(job, preferences, *, now=None):
    if job.get("listing_state") == "closed":
        return Assessment("exclude", "The posting was absent from two complete scans of each known source.")
    if job.get("deadline") and deadline_passed(job["deadline"], now or datetime.now(timezone.utc)):
        return Assessment("exclude", "The stated application deadline has passed.")
    title, location = job["title"], job["location"]
    description = job.get("description", "")
    targets = _targets(preferences["roles"])
    role = bool(targets and any(
        re.search(r"\b(?:" + ROLE_GROUPS[target.casefold()] + r")\b", title, re.I)
        if target.casefold() in ROLE_GROUPS else re.search(_word(target), title, re.I)
        for target in targets
    ))
    if OTHER_FUNCTIONS.search(title) or not role:
        return Assessment("exclude", "The title does not match your target roles.")
    if job.get("location_conflict"):
        return Assessment("review", "Employer sources report conflicting applicant locations.")
    place = _location_status(location, preferences["locations"])
    if REMOTE.search(location) or GLOBAL.search(location):
        described_place = _remote_description_status(description, preferences["locations"])
        if (place, described_place) in {("match", "exclude"), ("exclude", "match")}:
            return Assessment("review", "The remote location and a country restriction in the description conflict.")
        if described_place is not None and place == "review":
            place = described_place
        elif described_place == "review":
            return Assessment("review", "Verify the applicant locations stated in the posting.")
    if place == "exclude":
        return Assessment("exclude", "The stated location is outside your preferences.")
    if SENIOR.search(title) and not JUNIOR.search(title):
        return Assessment("exclude", "The title indicates a senior role.")
    if SENIOR.search(title) and JUNIOR.search(title):
        return Assessment("review", "The title contains both senior and early-career signals.")
    description = _required_description(description)
    if EDUCATION_GATE.search(description):
        return Assessment("review", "Verify that you meet the stated degree or graduation requirement.")
    minimums = []
    for match in YEARS.finditer(description):
        before = description[max(0, match.start() - 32):match.start()]
        after = description[match.end():match.end() + 25]
        if re.search(r"(?:up to|at most|maximum(?: of)?|less than)\s*$|"
                     r"(?:preferred|desirable|bonus|nice to have)(?: qualifications?)?\s*[:–-]\s*$", before, re.I) or re.match(
                r"\s*(?:is\s+)?(?:preferred|a plus|nice to have)", after, re.I):
            continue
        minimums.append(match)
    if minimums and max(float(match[1]) for match in minimums) > preferences["max_years"]:
        if any(float(match[1]) <= preferences["max_years"] for match in minimums) and any(
            re.search(r"\bor\b", description[before.end():after.start()], re.I)
            for before, after in zip(minimums, minimums[1:])
        ):
            return Assessment("review", "The posting gives different experience requirements for alternative qualifications.")
        return Assessment("exclude", "The description states experience above your target.")
    if place == "review":
        return Assessment("review", "Check whether applicants in your location are eligible.")
    if job.get("listing_state") == "possibly_closed":
        return Assessment("review", "The latest complete scan did not include this posting.")
    if minimums or JUNIOR.search(title) or effective_type(job) == "internship":
        return Assessment("match", "The role, location and early-career signals match your preferences.")
    return Assessment("review", "The posting does not confirm the experience level.")


def effective_type(job):
    return job_kind(job["title"]) if job.get("job_type", "unknown") == "unknown" else job["job_type"]


def filter_jobs(jobs, preferences, keywords="", job_type="all", fit="all"):
    terms = keywords.casefold().split()
    return [
        job for job in jobs
        if all(term in f"{job['title']} {job['company']} {job['location']}".casefold() for term in terms)
        and (job_type == "all" or effective_type(job) == job_type)
        and (fit == "all" or assess(job, preferences).status == fit)
    ]


def duplicate_suggestions(job, candidates):
    title = " ".join(re.findall(r"\w+", job["title"].casefold()))
    if not title:
        return []
    return [
        candidate for candidate in candidates
        if SequenceMatcher(None, title, " ".join(re.findall(r"\w+", candidate["title"].casefold()))).ratio() >= 0.88
    ][:5]
