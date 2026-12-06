"""Opt-in regression for real browser form submission and local data recovery."""

from contextlib import contextmanager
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
