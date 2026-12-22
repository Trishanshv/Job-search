import pytest

from job_search.matching import assess, filter_jobs


PREFERENCES = {
    "roles": "Software engineering, AI/ML, Data",
    "locations": "India, Remote open to India",
    "max_years": 2,
}


def posting(location, title="Software Engineer Intern", description="Build internal Python services."):
    return {
        "title": title,
        "company": "Example Labs",
        "location": location,
        "description": description,
        "job_type": "internship",
    }


@pytest.mark.parametrize(
    ("location", "expected"),
    [
        ("Pune, India", "match"),
        ("Remote – India", "match"),
        ("Remote", "review"),
        ("Remote – US only", "exclude"),
    ],
)
def test_matching_distinguishes_known_possible_and_ineligible_remote_jobs(location, expected):
    result = assess(posting(location), PREFERENCES)
    assert result.status == expected
    assert result.reason


def test_matching_distinguishes_required_and_preferred_experience():
    required = posting("Pune, India", description="Requires 3 years of experience.")
    preferred = posting("Pune, India", description="3 years of experience preferred.")

    assert assess(required, PREFERENCES).status == "exclude"
    assert assess(preferred, PREFERENCES).status == "match"


def test_custom_city_preference_does_not_expand_to_the_entire_country():
    city_only = {**PREFERENCES, "locations": "Pune"}
    assert assess(posting("Pune, India"), city_only).status == "match"
    assert assess(posting("Mumbai, India"), city_only).status == "exclude"


def test_us_state_abbreviation_in_is_not_india():
    assert assess(posting("Indianapolis, IN"), PREFERENCES).status == "exclude"


def test_cpp_role_preference_can_include_punctuation():
    cpp_roles = {**PREFERENCES, "roles": "C++"}
    job = posting("Pune, India", title="Junior C++ Developer")
    assert assess(job, cpp_roles).status == "match"


def test_alternative_qualification_paths_are_not_all_required():
    job = posting(
        "Pune, India",
        title="Software Engineer I",
        description="Bachelor's degree and 4 years of experience, or master's degree and 1 year of experience.",
    )
    assert assess(job, PREFERENCES).status != "exclude"


def test_ambiguous_mixed_seniority_title_goes_to_review():
    job = posting("Pune, India", title="Senior / Junior Software Engineer")
    assert assess(job, PREFERENCES).status == "review"


def test_foreign_remote_restriction_does_not_remove_separate_onsite_india_option():
    job = posting("Remote (US only) / Bengaluru, India")
    assert assess(job, PREFERENCES).status == "match"


def test_worldwide_location_with_conflicting_description_needs_review():
    job = posting("Remote worldwide", description="This role is open to candidates in the United States only.")
    assert assess(job, PREFERENCES).status == "review"


def test_saved_search_filters_keywords_role_type_and_fit_together():
    fits = posting("Pune, India", title="Backend Software Engineer Intern")
    uncertain = posting("Remote", title="Backend Software Engineer Intern")
    full_time = {**posting("Pune, India", title="Backend Software Engineer"), "job_type": "full-time"}
    other = posting("Pune, India", title="Frontend Software Engineer Intern")

    assert filter_jobs(
        [fits, uncertain, full_time, other],
        PREFERENCES,
        keywords="backend",
        job_type="internship",
        fit="match",
    ) == [fits]



@pytest.mark.parametrize(("location", "description", "expected"), [
    ("Remote", "Only candidates in the United States may apply.", "exclude"),
    ("Remote / India", "Only candidates in the United States may apply.", "review"),
    ("Remote", "Only candidates based in India may apply.", "match"),
    ("Remote", "Applicants may work remotely from anywhere in the world.", "match"),
    ("Remote", "Remote eligibility varies by position and will be confirmed.", "review"),
])
def test_applicant_restrictions_in_posting_text_refine_remote_eligibility(location, description, expected):
    assert assess(posting(location, description=description), PREFERENCES).status == expected


def test_mandatory_experience_written_as_years_working_respects_target():
    job = posting("Pune, India", title="Junior Software Engineer",
                  description="Must have at least 5 years working as a backend developer.")
    assert assess(job, PREFERENCES).status == "exclude"


def test_preferred_qualification_heading_does_not_create_a_mandatory_experience_gate():
    job = posting("Pune, India", title="Graduate Software Engineer",
                  description="Required Qualifications\n- Programming fundamentals\n"
                              "Preferred Qualifications\n- Familiarity with Linux and common developer workflows.\n"
                              "- 5 years of experience with Python.")
    assert assess(job, PREFERENCES).status == "match"


@pytest.mark.parametrize("requirement", [
    "Applicants must hold a PhD in Computer Science.",
    "Only candidates graduating in 2027 may apply.",
])
def test_unverified_mandatory_degree_or_graduation_requirement_blocks_immediate_match(requirement):
    result = assess(posting("Pune, India", description=requirement), PREFERENCES)
    assert result.status != "match"


def test_eligibility_quotes_preserve_qualifiers_and_do_not_invent_terms():
    from job_search.matching import posting_evidence

    text = ("Class of 2028 only.\nPreferred: 1 year of experience.\n"
            "This is a 6-month internship. No PPO or visa sponsorship.\n")
    excerpts = posting_evidence(text)
    assert set(excerpts) == {"Graduation", "Experience", "Duration", "Conversion", "Work eligibility"}
    assert "No PPO" in excerpts["Conversion"]
    assert "Preferred" in excerpts["Experience"]
    assert all(quote in text for quote in excerpts.values())
    assert not posting_evidence("")
