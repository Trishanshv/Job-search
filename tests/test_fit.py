from copy import deepcopy
from dataclasses import replace
import io
import json

import pytest

from job_search.db import Store
from job_search.discovery import Scan, Source
from job_search.fit import FitError, OllamaClient, validate_report
from job_search.fit_worker import get_fit, process_fit, queue_fit, save_profile, set_override
from job_search.models import Posting
from job_search.monitor import run_cycle


FACTS = "Built a Python API for an academic project. Documented deployment steps."
DESCRIPTION = (
    "Build and maintain Python APIs. This internship is open to applicants in India. "
    "Prior Docker experience is useful."
)


def grounded_report():
    return {
        "eligibility": {
            "value": "Open to applicants in India",
            "evidence": "This internship is open to applicants in India.",
        },
        "experience": {"value": "Unknown", "evidence": ""},
        "location": {"value": "Pune, India", "evidence": "Pune, India"},
        "deadline": {"value": "Unknown", "evidence": ""},
        "skills": [{"value": "Python APIs", "evidence": "Build and maintain Python APIs."}],
        "gaps": [{"value": "Docker experience", "evidence": "Prior Docker experience is useful."}],
        "matches": [{
            "requirement": "Python",
            "job_evidence": "Build and maintain Python APIs.",
            "profile_evidence": "Built a Python API for an academic project.",
        }],
    }


def fit_job():
    return {
        "title": "Software Engineer Intern",
        "company": "Example Labs",
        "location": "Pune, India",
        "description": DESCRIPTION,
        "deadline": "",
    }


def test_report_retains_claims_grounded_in_job_and_candidate_facts():
    report = validate_report(grounded_report(), fit_job(), FACTS)
    assert report["eligibility"]["value"] == "Open to applicants in India"
    assert report["skills"][0]["evidence"] == "Build and maintain Python APIs."
    assert report["matches"][0]["profile_evidence"] == "Built a Python API for an academic project."


def test_report_drops_unsupported_claims_and_profile_matches():
    payload = grounded_report()
    payload["deadline"] = {"value": "December 25", "evidence": "Apply before December 25."}
    payload["skills"].append({"value": "Kubernetes", "evidence": "Kubernetes is required."})
    payload["matches"].append({
        "requirement": "Docker experience",
        "job_evidence": "Prior Docker experience is useful.",
        "profile_evidence": "Managed Docker containers in production.",
    })
    report = validate_report(payload, fit_job(), FACTS)

    assert report["deadline"]["value"].casefold() == "unknown"
    assert not report["deadline"]["evidence"]
    assert [skill["value"] for skill in report["skills"]] == ["Python APIs"]
    assert [match["requirement"] for match in report["matches"]] == ["Python"]


def test_report_rejects_invented_value_and_negated_profile_evidence():
    facts = "I have never used Python in a project."
    payload = grounded_report()
    payload["eligibility"]["value"] = "Open to US applicants"
    payload["matches"][0]["profile_evidence"] = facts
    report = validate_report(payload, fit_job(), facts)

    assert report["eligibility"]["value"].casefold() == "unknown"
    assert not report["eligibility"]["evidence"]
    assert report["matches"] == []


@pytest.mark.parametrize("bad_shape", ["missing_key", "wrong_section", "wrong_nested_type"])
def test_report_rejects_malformed_payload_shapes(bad_shape):
    payload = deepcopy(grounded_report())
    if bad_shape == "missing_key":
        del payload["location"]
    elif bad_shape == "wrong_section":
        payload["skills"] = {"value": "Python"}
    else:
        payload["matches"][0]["profile_evidence"] = 42

    with pytest.raises(FitError):
        validate_report(payload, fit_job(), FACTS)


def test_ollama_client_only_contacts_loopback_and_requests_schema_output(monkeypatch):
    requests = []
    digest = "b" * 64

    class Response(io.BytesIO):
        status = 200

    class Connection:
        def __init__(self, host, port, timeout):
            assert host == "127.0.0.1"
            assert port == 11434
            assert timeout > 0

        def request(self, method, path, body=None, headers=None):
            self.path = path
            requests.append((method, path, json.loads(body) if body is not None else None))

        def getresponse(self):
            data = (
                {"models": [{"name": "qwen3:4b", "digest": digest}]}
                if self.path == "/api/tags" else {"message": {"content": json.dumps(grounded_report())}}
            )
            return Response(json.dumps(data).encode())

        def close(self):
            pass

    monkeypatch.setattr("job_search.fit.HTTPConnection", Connection)
    client = OllamaClient()
    job = {**fit_job(), "unused_internal_field": "Do not include this extra field."}
    assert client.digest("qwen3:4b") == digest
    assert client.analyze("qwen3:4b", job, FACTS) == grounded_report()

    assert [item[:2] for item in requests] == [("GET", "/api/tags"), ("POST", "/api/chat")]
    request = requests[1][2]
    assert request["format"]["type"] == "object"
    assert request["format"]["additionalProperties"] is False
    assert set(request["format"]["required"]) == set(grounded_report())
    context = json.loads(request["messages"][1]["content"])
    assert context["profile_facts"] == FACTS
    assert "unused_internal_field" not in context["posting"]


class FixtureOllama:
    def __init__(self):
        self.analysis_calls = []
        self.model_digest = "fixture-revision-a"

    def digest(self, model):
        return self.model_digest

    def analyze(self, model, job, facts):
        self.analysis_calls.append((model, job["description"], facts))
        return grounded_report()


@pytest.fixture
def fit_store(tmp_path):
    store = Store(tmp_path / "workspace.sqlite3")
    store.initialize()
    save_profile(store, FACTS, "qwen3:4b")
    posting = Posting(url="https://example.com/jobs/python-intern", **fit_job())
    return store, posting, store.save_posting(posting)


def test_ollama_rejects_remote_model_reported_by_local_service(monkeypatch):
    client = OllamaClient()
    monkeypatch.setattr(client, "_request", lambda _path: {"models": [{
        "name": "qwen3:4b", "digest": "a" * 64, "remote_host": "https://example.invalid",
    }]})
    with pytest.raises(FitError, match="remote service"):
        client.digest("qwen3:4b")


def test_persisted_pending_fit_requests_resume_and_reuse_current_result(fit_store):
    store, posting, job_id = fit_store
    client = FixtureOllama()
    assert get_fit(store, job_id) is None
    queue_fit(store, job_id)
    assert get_fit(store, job_id)["status"] == "pending"
    assert client.analysis_calls == []

    restarted = Store(store.path)
    restarted.initialize()
    assert process_fit(restarted, client=client)
    result = get_fit(restarted, job_id)
    assert result["status"] == "complete"
    assert result["report"]["matches"][0]["requirement"] == "Python"
    assert result["model"] == "qwen3:4b"
    assert result["digest"] == client.model_digest

    # A repeat sighting with identical text should leave the analysis reusable.
    assert restarted.save_posting(posting) == job_id
    queue_fit(restarted, job_id)
    process_fit(restarted, client=client)
    assert len(client.analysis_calls) == 1


def test_cache_invalidates_when_job_profile_or_model_changes(fit_store):
    store, posting, job_id = fit_store
    client = FixtureOllama()
    queue_fit(store, job_id)
    assert process_fit(store, client=client)

    new_facts = FACTS + " Took part in an open-source code review."
    save_profile(store, new_facts, "qwen3:4b")
    assert get_fit(store, job_id) is None
    queue_fit(store, job_id)
    assert process_fit(store, client=client)
    assert client.analysis_calls[-1][2] == new_facts

    revised = replace(posting, description=DESCRIPTION + " Rust experience is optional.")
    assert store.save_posting(revised) == job_id
    assert get_fit(store, job_id) is None
    queue_fit(store, job_id)
    assert process_fit(store, client=client)
    assert client.analysis_calls[-1][1] == revised.description

    save_profile(store, new_facts, "llama3.2:3b")
    assert get_fit(store, job_id) is None
    queue_fit(store, job_id)
    assert process_fit(store, client=client)
    assert client.analysis_calls[-1][0] == "llama3.2:3b"
    assert len(client.analysis_calls) == 4


def test_forced_refresh_can_use_changed_model_digest_under_same_tag(fit_store):
    store, _, job_id = fit_store
    client = FixtureOllama()
    queue_fit(store, job_id)
    assert process_fit(store, client=client)
    initial = get_fit(store, job_id)
    client.model_digest = "fixture-revision-b"

    queue_fit(store, job_id, force=True)
    assert process_fit(store, client=client)
    refreshed = get_fit(store, job_id)
    assert refreshed["digest"] == "fixture-revision-b"
    assert refreshed["digest"] != initial["digest"]
    assert len(client.analysis_calls) == 2


def test_worker_discards_analysis_if_profile_changes_during_model_call(fit_store):
    store, _, job_id = fit_store
    queue_fit(store, job_id)
    changed = FACTS + " Added a project review."

    class ChangingProfile(FixtureOllama):
        def analyze(self, model, job, facts):
            save_profile(store, changed, model)
            return super().analyze(model, job, facts)

    assert process_fit(store, client=ChangingProfile())
    assert get_fit(store, job_id) is None

    new_client = FixtureOllama()
    queue_fit(store, job_id)
    assert process_fit(store, client=new_client)
    assert new_client.analysis_calls[-1][2] == changed
    assert get_fit(store, job_id)["status"] == "complete"


def test_worker_does_not_cache_report_if_model_changes_mid_request(fit_store):
    store, _, job_id = fit_store
    queue_fit(store, job_id)

    class ChangingModel(FixtureOllama):
        def analyze(self, model, job, facts):
            self.model_digest = "fixture-revision-b"
            return super().analyze(model, job, facts)

    assert process_fit(store, client=ChangingModel())
    result = get_fit(store, job_id)
    assert result["status"] == "failed"
    assert result["report"] is None
    assert result["error"]


def test_local_model_failure_is_visible_and_does_not_mutate_job_history(fit_store):
    store, _, job_id = fit_store
    store.set_stage(job_id, "applied", "Submitted from the employer site")
    queue_fit(store, job_id)

    class UnavailableOllama(FixtureOllama):
        def digest(self, model):
            raise FitError("Fixture model unavailable")

    assert process_fit(store, client=UnavailableOllama())

    result = get_fit(store, job_id)
    assert result["status"] == "failed"
    assert result["report"] is None
    assert result["error"]
    assert store.get_job(job_id)["stage"] == "applied"
    assert store.stage_history(job_id)[0]["note"] == "Submitted from the employer site"

    queue_fit(store, job_id, force=True)
    assert process_fit(store, client=FixtureOllama())
    assert get_fit(store, job_id)["status"] == "complete"


def test_manual_fit_override_can_be_saved_and_cleared_independently(fit_store):
    store, _, job_id = fit_store
    set_override(store, job_id, "review", "Check graduation year with employer")
    override = get_fit(store, job_id)["override"]
    assert override == {"label": "review", "note": "Check graduation year with employer"}

    set_override(store, job_id, "", "")
    result = get_fit(store, job_id)
    assert result is None or not result["override"]


def test_discovery_and_phone_alerts_continue_when_ollama_fails(fit_store, monkeypatch):
    store, _, fit_job_id = fit_store
    queue_fit(store, fit_job_id)

    class DisconnectedOllama:
        def digest(self, model):
            raise FitError("Fixture local connection refused")

    assert process_fit(store, client=DisconnectedOllama())
    assert get_fit(store, fit_job_id)["status"] == "failed"
    store.configure_monitor("job-search-fixture-topic", True)

    source = Source("greenhouse", "example-fallback", "Example Labs")
    source_id = store.save_source(source)
    old = Posting(
        "Backend Intern", source.company, "https://example.com/careers?jobId=1001",
        location="Pune, India", source=source.key, external_id="1001", job_type="internship",
    )
    new = replace(old, external_id="1002", url="https://example.com/careers?jobId=1002")
    store.record_scan(source_id, Scan([old]))
    sent = []

    def fetch(current):
        return Scan([old, new]) if current == source else Scan([], complete=False)

    monkeypatch.setattr("job_search.monitor.fetch_source", fetch)
    monkeypatch.setattr("job_search.monitor.publish", lambda *message: sent.append(message) or "fixture-push")

    assert dict(run_cycle(store, force=True))[source_id] == "complete"
    assert [message[3] for message in sent] == [new.url]
    assert get_fit(store, fit_job_id)["status"] == "failed"
