"""The explorer page, used in a real browser against the real API.

The other tests of the page only read its files. These need ``requirements-api.txt``,
``requirements-browser.txt`` and ``python -m playwright install chromium``, and they are
skipped without them. The CI job that exists to run them sets ``PV_BESS_REQUIRE_BROWSER``,
so that something missing there is an error and not a skip.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from pv_bess.dispatch import optimize_dispatch
from pv_bess.finance import evaluate_financials
from pv_bess.io import parse_scenario, write_results

_REQUIRED = os.environ.get("PV_BESS_REQUIRE_BROWSER") == "1"
_AVAILABLE = _REQUIRED or all(
    find_spec(name) for name in ("fastapi", "python_multipart", "uvicorn", "playwright")
)

if _AVAILABLE:
    import uvicorn
    from playwright.sync_api import Page, Route, expect, sync_playwright

    from pv_bess.api import create_app

SAMPLE_DATA = Path(__file__).resolve().parents[1] / "sample-data"
DISPATCH = "**/api/v1/dispatch"
COMPLETE = "Dispatch complete"
WAIT_MS = 30_000
"""What a start or a solve may take on a busy runner, in milliseconds."""


def upload(name: str, content: bytes) -> dict[str, Any]:
    return {"name": name, "mimeType": "application/octet-stream", "buffer": content}


@unittest.skipUnless(_AVAILABLE, "the optional browser dependencies are not installed")
class ExplorerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.scenario = upload("scenario.json", (SAMPLE_DATA / "scenario.json").read_bytes())
        cls.hourly = upload("hourly.csv", (SAMPLE_DATA / "hourly.csv").read_bytes())

        server = uvicorn.Server(uvicorn.Config(create_app(), port=0, log_level="warning"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join, 10)
        cls.addClassCleanup(setattr, server, "should_exit", True)
        deadline = time.monotonic() + WAIT_MS / 1_000
        while not server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("the server did not start")
            time.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        cls.url = f"http://127.0.0.1:{port}/"

        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        cls.browser = playwright.chromium.launch()
        cls.addClassCleanup(cls.browser.close)

    def open_page(self) -> Page:
        """Open the explorer, and fail the test on anything that the browser reports."""

        page = self.browser.new_page()
        self.addCleanup(page.close)
        problems: list[str] = []
        page.on("pageerror", lambda error: problems.append(str(error)))
        # The browser also logs each response with an error status, and the tests ask for some.
        page.on(
            "console",
            lambda message: (
                problems.append(message.text)
                if message.type == "error" and "Failed to load resource" not in message.text
                else None
            ),
        )
        self.addCleanup(lambda: self.assertEqual(problems, []))
        page.goto(self.url)
        return page

    def run_files(self, page: Page, time_series: dict[str, Any]) -> None:
        page.set_input_files("#scenario-input", self.scenario)
        page.set_input_files("#time-series-input", time_series)
        page.click("#run-button")

    def page_with_a_result(self, time_series: dict[str, Any] | None = None) -> Page:
        page = self.open_page()
        self.run_files(page, time_series or self.hourly)
        expect(page.locator("#status-title")).to_have_text(COMPLETE, timeout=WAIT_MS)
        expect(page.locator("#results")).to_be_visible()
        expect(page.locator("#empty-state")).to_be_hidden()
        return page

    def test_a_result_shows_the_figures_of_the_api(self) -> None:
        page = self.page_with_a_result()

        response = page.request.post(
            f"{self.url}api/v1/dispatch",
            multipart={"scenario": self.scenario, "time_series": self.hourly},
        )
        result = response.json()
        npv = result["financial_summary"]["npv_eur"]
        expect(page.locator("#metric-npv")).to_have_text(f"{npv:,.0f} EUR")
        expect(page.locator("#result-summary")).to_contain_text(result["scenario_name"])
        expect(page.locator("#result-summary")).to_contain_text("24 intervals of 1 h")

    def test_a_result_is_downloaded_as_the_files_of_the_command_line(self) -> None:
        # Python writes numbers as small as these with an exponent, and JavaScript does not.
        header, _, *rest = self.hourly["buffer"].splitlines()
        first = b"2026-06-15T00:00:00+00:00,0.00001234,0.000056"
        time_series = upload("small.csv", b"\n".join([header, first, *rest]))
        page = self.page_with_a_result(time_series)
        # The page still shows the run of the first file, so that is the one to download.
        page.set_input_files("#time-series-input", self.hourly)

        downloaded = {}
        for name in ("summary.json", "dispatch.csv"):
            with page.expect_download() as download:
                page.get_by_role("button", name=f"Download {name}").click()
            self.assertEqual(download.value.suggested_filename, name)
            downloaded[name] = Path(download.value.path()).read_bytes()

        scenario, assumptions = parse_scenario(self.scenario["buffer"], time_series["buffer"])
        dispatch = optimize_dispatch(scenario)
        financial = evaluate_financials(dispatch, scenario, assumptions)
        with tempfile.TemporaryDirectory() as directory:
            paths = write_results(directory, dispatch, financial)
            written = {path.name: path.read_bytes() for path in paths}

        self.assertIn(b",1.234e-05,5.6e-05,", written["dispatch.csv"])
        self.assertEqual(downloaded["dispatch.csv"], written["dispatch.csv"])
        summaries = [json.loads(files["summary.json"]) for files in (downloaded, written)]
        for summary in summaries:
            del summary["generated_at_utc"]
        self.assertEqual(*summaries)

    def test_a_failed_run_takes_the_earlier_result_away(self) -> None:
        def internal_error(route: Route) -> None:
            route.fulfill(status=500, json={"detail": "internal server error"})

        def no_schedule(route: Route) -> None:
            route.fulfill(json={"scenario_name": "Another scenario"})

        def lost_connection(route: Route) -> None:
            route.abort()

        for failure in (None, internal_error, no_schedule, lost_connection):
            with self.subTest("a file that is refused" if failure is None else failure.__name__):
                page = self.page_with_a_result()
                if failure is not None:
                    page.route(DISPATCH, failure)
                broken = upload("broken.csv", b"time,power,price\n")

                self.run_files(page, broken if failure is None else self.hourly)

                expect(page.locator("#status-title")).to_have_text("Dispatch failed")
                expect(page.locator("#results")).to_be_hidden()
                expect(page.locator("#empty-state")).to_be_visible()
                expect(page.locator("#empty-state")).to_contain_text("The last run failed")

    def test_a_busy_server_is_told_apart_from_a_broken_one(self) -> None:
        def busy(route: Route) -> None:
            route.fulfill(status=503, json={"detail": "too many runs are in progress"})

        def broken(route: Route) -> None:
            route.fulfill(status=500, json={"detail": "internal server error"})

        for answer, message in (
            (busy, "The server is busy. too many runs are in progress"),
            (broken, "The dispatch API failed. internal server error"),
        ):
            with self.subTest(answer.__name__):
                page = self.open_page()
                page.route(DISPATCH, answer)

                self.run_files(page, self.hourly)

                expect(page.locator("#status-title")).to_have_text("Dispatch failed")
                expect(page.locator("#status-detail")).to_have_text(message)

    def test_a_run_after_a_failed_one_shows_its_result(self) -> None:
        page = self.open_page()
        self.run_files(page, upload("broken.csv", b"time,power,price\n"))
        expect(page.locator("#status-title")).to_have_text("Dispatch failed")

        self.run_files(page, self.hourly)

        expect(page.locator("#status-title")).to_have_text(COMPLETE, timeout=WAIT_MS)
        expect(page.locator("#results")).to_be_visible()
        expect(page.locator("#empty-state")).to_be_hidden()

    def test_a_run_in_progress_shows_no_earlier_result_and_keeps_its_files(self) -> None:
        page = self.page_with_a_result()
        held: list[Route] = []
        page.route(DISPATCH, lambda route: held.append(route))

        page.click("#run-button")

        expect(page.locator("#status-title")).to_have_text("Running the dispatch optimization")
        expect(page.locator("#results")).to_be_hidden()
        expect(page.locator("#empty-state")).to_contain_text("Waiting for the result")
        for selector in ("#scenario-input", "#time-series-input", "#run-button"):
            expect(page.locator(selector)).to_be_disabled()

        while not held:
            page.wait_for_timeout(20)
        held[0].continue_()

        expect(page.locator("#results")).to_be_visible(timeout=WAIT_MS)
        for selector in ("#scenario-input", "#time-series-input", "#run-button"):
            expect(page.locator(selector)).to_be_enabled()

    def test_a_result_says_that_the_selected_files_have_changed(self) -> None:
        page = self.page_with_a_result()
        notice = page.locator("#other-files-notice")
        expect(notice).to_be_hidden()

        page.set_input_files("#time-series-input", {**self.hourly, "name": "next-day.csv"})

        expect(notice).to_be_visible()
        expect(notice).to_contain_text("scenario.json and hourly.csv")

        page.click("#run-button")

        expect(page.locator("#status-title")).to_have_text(COMPLETE, timeout=WAIT_MS)
        expect(page.locator("#results")).to_be_visible()
        expect(notice).to_be_hidden()


if __name__ == "__main__":
    unittest.main()
