"""Opt-in regression for real browser form submission and local data recovery."""

from contextlib import contextmanager
from datetime import date, timedelta
import os
import subprocess
import sys
from threading import Thread

import pytest

from job_search.db import Store
from job_search.web import create_server


@contextmanager
def serve(path):
    store = Store(path)
    store.initialize()
    with create_server(store) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            worker.join(timeout=3)


def test_browser_retains_application_after_backup_and_restart(tmp_path):
    channel = os.environ.get("JOB_SEARCH_BROWSER")
    if not channel:
        pytest.skip("Set JOB_SEARCH_BROWSER=msedge to run the real-browser workflow.")
    from playwright.sync_api import expect, sync_playwright

    database = tmp_path / "workspace.sqlite3"
    backup = tmp_path / "backup.sqlite3"
    restored = tmp_path / "restored.sqlite3"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=channel, headless=True)
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(6000)
            with serve(database) as url:
                page.goto(url)
                form = page.get_by_role("heading", name="Add a job").locator("..")
                form.get_by_label("Company").fill("Example Labs")
                form.get_by_label("Job title").fill("Backend Intern")
                form.get_by_label("Posting link").fill("https://example.com/careers?jobId=301")
                form.get_by_role("button", name="Add job").click()
                expect(page.get_by_role("heading", name="Backend Intern", exact=True)).to_be_visible()
                for stage in ("saved", "applied", "interview"):
                    page.get_by_label("Stage", exact=True).select_option(stage)
                    page.get_by_role("button", name="Save stage").click()
                    expect(page.locator(".timeline li").first).to_contain_text(stage.title())
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                subprocess.run([sys.executable, "-m", "job_search", "--db", str(database),
                                "backup", str(backup)], check=True)
            subprocess.run([sys.executable, "-m", "job_search", "--db", str(restored),
                            "restore", str(backup)], check=True)
            with serve(restored) as url:
                page.goto(url + "/?view=applications")
                page.get_by_role("link", name="Backend Intern").click()
                expect(page.locator(".timeline li")).to_have_count(3)
                expect(page.locator(".timeline li").first).to_contain_text("Interview")
        finally:
            browser.close()


def test_browser_reviews_application_package_from_verified_cv(tmp_path):
    channel = os.environ.get("JOB_SEARCH_BROWSER")
    if not channel:
        pytest.skip("Set JOB_SEARCH_BROWSER=msedge to run the real-browser workflow.")
    from playwright.sync_api import expect, sync_playwright

    with serve(tmp_path / "workspace.sqlite3") as url, sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=channel, headless=True)
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(6000)
            original = "Candidate\nNo professional experience with:\nKubernetes\nProjects:\nBuilt Python APIs."
            page.goto(url + "/cv")
            page.get_by_label("Original CV text").fill(original)
            page.get_by_role("button", name="Save verified CV").click()
            expect(page.get_by_label("Original CV text")).to_have_value(original)
            page.goto(url)
            form = page.get_by_role("heading", name="Add a job").locator("..")
            form.get_by_label("Company").fill("Example Labs")
            form.get_by_label("Job title").fill("Python Software Engineer Intern")
            form.get_by_label("Posting link").fill("https://example.com/careers?jobId=245")
            form.get_by_role("button", name="Add job").click()
            page.get_by_role("button", name="Create application draft").click()
            expect(page.get_by_role("heading", name="Original CV")).to_be_visible()
            tailored = page.get_by_role("heading", name="Tailored CV").locator("..")
            expect(tailored).to_contain_text("Built Python APIs.")
            expect(tailored).not_to_contain_text("Kubernetes")
            page.get_by_role("button", name="Mark reviewed").click()
            with page.expect_download() as event:
                page.get_by_role("button", name="Export application package").click()
            assert event.value.suggested_filename.endswith(".md")
            assert "Built Python APIs." in event.value.path().read_text(encoding="utf-8")

            due = (date.today() + timedelta(days=2)).isoformat()
            page.get_by_label("Due date").fill(due)
            page.get_by_label("Follow-up note").fill("Ask about interview availability")
            page.get_by_role("button", name="Add follow-up").click()
            page.goto(url + "/actions")
            expect(page.get_by_text("Ask about interview availability")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        finally:
            browser.close()
