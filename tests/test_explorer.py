"""The explorer page, used in a real browser against the real API.

The other tests of the page only read its files. These need ``requirements-api.txt``,
``requirements-browser.txt`` and ``python -m playwright install chromium``, and they are
skipped without them. The CI job that exists to run them sets ``PV_BESS_REQUIRE_BROWSER``,
so that something missing there is an error and not a skip.
"""

from __future__ import annotations

import json
import os
import re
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
ACTION_MS = 10_000
"""What the page itself may take, which never waits for a solve."""

FLOWS = {
    "price": ("market_price_eur_per_mwh", "EUR/MWh"),
    "pv-power": ("pv_power_kw", "kW"),
    "pv-export": ("pv_export_kw", "kW"),
    "battery-export": ("battery_export_kw", "kW"),
    "pv-charge": ("pv_charge_kw", "kW"),
    "grid-charge": ("grid_charge_kw", "kW"),
    "curtailed": ("curtailed_pv_kw", "kW"),
    "soc-start": ("soc_start_kwh", "kWh"),
    "soc-end": ("soc_end_kwh", "kWh"),
}
"""Where the page shows each number of an interval, and with which unit."""


def upload(name: str, content: bytes) -> dict[str, Any]:
    return {"name": name, "mimeType": "application/octet-stream", "buffer": content}


def changed(scenario: dict[str, Any], block: str, **values: Any) -> dict[str, Any]:
    """An upload of a scenario with other values in one of its blocks."""

    content = json.loads(scenario["buffer"])
    content[block].update(values)
    return upload("scenario.json", json.dumps(content).encode())


@unittest.skipUnless(_AVAILABLE, "the optional browser dependencies are not installed")
class ExplorerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.scenario = upload("scenario.json", (SAMPLE_DATA / "scenario.json").read_bytes())
        cls.hourly = upload("hourly.csv", (SAMPLE_DATA / "hourly.csv").read_bytes())
        month = SAMPLE_DATA / "monthly"
        cls.month_scenario = upload("scenario.json", (month / "scenario.json").read_bytes())
        cls.month = upload("hourly.csv", (month / "hourly.csv").read_bytes())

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

    def open_page(self, script: str = "", **options: Any) -> Page:
        """Open the explorer, and fail the test on anything that the browser reports.

        ``script`` runs before those of the page, and ``options`` are those of the browser.
        """

        page = self.browser.new_page(**options)
        self.addCleanup(page.close)
        page.set_default_timeout(ACTION_MS)
        page.add_init_script(script)
        problems: list[str] = []
        page.on("pageerror", lambda error: problems.append(str(error)))
        page.on(
            "request",
            lambda request: (
                None
                if request.url.startswith((self.url, "blob:", "data:"))
                else problems.append(f"a request to {request.url}")
            ),
        )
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
        page.goto(self.url, timeout=WAIT_MS)
        return page

    def run_files(
        self, page: Page, time_series: dict[str, Any], scenario: dict[str, Any] | None = None
    ) -> None:
        page.set_input_files("#scenario-input", scenario or self.scenario)
        page.set_input_files("#time-series-input", time_series)
        page.click("#run-button")

    def page_with_a_result(
        self,
        time_series: dict[str, Any] | None = None,
        scenario: dict[str, Any] | None = None,
        **options: Any,
    ) -> Page:
        page = self.open_page(**options)
        self.run_files(page, time_series or self.hourly, scenario)
        expect(page.locator("#status-title")).to_have_text(COMPLETE, timeout=WAIT_MS)
        expect(page.locator("#results")).to_be_visible()
        expect(page.locator("#empty-state")).to_be_hidden()
        return page

    def ask_api(
        self,
        page: Page,
        time_series: dict[str, Any] | None = None,
        scenario: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """The answer of the API itself, without the page."""

        files = {"scenario": scenario or self.scenario, "time_series": time_series or self.hourly}
        response = page.request.post(f"{self.url}api/v1/dispatch", multipart=files, timeout=WAIT_MS)
        result: dict[str, Any] = response.json()
        return result

    def test_a_result_shows_the_figures_of_the_api(self) -> None:
        page = self.page_with_a_result()

        result = self.ask_api(page)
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

    def test_the_sample_day_gives_the_figures_of_the_api(self) -> None:
        page = self.open_page()

        page.click("#sample-button")

        expect(page.locator("#status-title")).to_have_text(COMPLETE, timeout=WAIT_MS)
        expect(page.locator("#scenario-file")).to_have_text("scenario.json")
        expect(page.locator("#time-series-file")).to_have_text("hourly.csv")
        result = self.ask_api(page)
        dispatch, financial = result["dispatch_summary"], result["financial_summary"]
        for element, text in {
            "metric-npv": f"{financial['npv_eur']:,.0f} EUR",
            "metric-irr": f"{financial['irr_fraction']:.2%}",
            "metric-simple-payback": "Not reached",
            "metric-lcos": f"{financial['lcos_eur_per_mwh']:.2f} EUR/MWh",
            "metric-added-value": f"{dispatch['incremental_operating_value_eur']:,.0f} EUR",
            "metric-curtailment": f"{dispatch['curtailment_reduction_fraction']:.0%}",
            "metric-cycles": f"{dispatch['equivalent_full_cycles']:.2f} cycles",
            "fact-first": "2026-06-15 00:00",
            "fact-last": "2026-06-15 23:00",
            "fact-zone": "UTC",
            "fact-length": "24 intervals of 1 h, 1 day",
            "fact-data": "Synthetic",
            "fact-economic": "✓ Proved optimal",
            "dispatch-hash": result["dispatch_input_sha256"],
            "analysis-hash": result["analysis_input_sha256"],
        }.items():
            with self.subTest(element):
                expect(page.locator(f"#{element}")).to_have_text(text)
        inputs = page.locator("#run-inputs")
        expect(inputs).to_contain_text("Energy capacity20,000 kWh DC")
        expect(inputs).to_contain_text("Discount rate8%")

    def test_the_values_of_an_interval_follow_the_keyboard(self) -> None:
        page = self.page_with_a_result()
        intervals = self.ask_api(page)["dispatch_intervals"]

        page.get_by_label("Interval", exact=True).focus()
        for key, presses, number, time_text in (
            ("Home", 1, 0, "Mon 2026-06-15, 00:00 to 01:00"),
            ("ArrowRight", 12, 12, "Mon 2026-06-15, 12:00 to 13:00"),
            ("End", 1, 23, "Mon 2026-06-15, 23:00 to 00:00"),
            ("ArrowLeft", 3, 20, "Mon 2026-06-15, 20:00 to 21:00"),
        ):
            for _ in range(presses):
                page.keyboard.press(key)
            expect(page.locator("#interval-time")).to_have_text(time_text)
            for name, (column, unit) in FLOWS.items():
                with self.subTest(f"{name} at {time_text}"):
                    # A state of charge also has its share of the capacity behind it.
                    text = re.compile(f"^{intervals[number][column]:,.0f} {unit}(, |$)")
                    expect(page.locator(f"#value-{name}")).to_have_text(text)

    def test_the_values_of_an_interval_follow_the_pointer(self) -> None:
        page = self.page_with_a_result()
        chart = page.locator("#chart-power")
        time_text = page.locator("#interval-time")
        chart.scroll_into_view_if_needed()
        box = chart.bounding_box()
        assert box is not None

        chart.hover(position={"x": box["width"] - 25, "y": 40})
        expect(time_text).to_have_text("Mon 2026-06-15, 23:00 to 00:00")
        places = page.locator("#dispatch-plots .cursor-line").evaluate_all(
            "lines => lines.map((line) => line.getAttribute('x1'))"
        )
        self.assertEqual(places, [places[0]] * 3)

        chart.click(position={"x": 2, "y": 40})
        expect(time_text).to_have_text("Mon 2026-06-15, 00:00 to 01:00")
        page.keyboard.press("ArrowRight")
        expect(time_text).to_have_text("Mon 2026-06-15, 01:00 to 02:00")

    def test_dates_and_times_are_those_of_the_file(self) -> None:
        time_series = upload("summer.csv", self.hourly["buffer"].replace(b"+00:00", b"+02:00"))
        scenario = changed(self.scenario, "dataset", timezone_name="Europe/Madrid")

        # The clock of this browser shows another day.
        page = self.page_with_a_result(time_series, scenario, timezone_id="Pacific/Honolulu")

        expect(page.locator("#fact-first")).to_have_text("2026-06-15 00:00")
        expect(page.locator("#fact-last")).to_have_text("2026-06-15 23:00")
        expect(page.locator("#fact-zone")).to_have_text("Europe/Madrid, UTC+02:00")
        labels = page.locator("#chart-charge .chart-label").all_text_contents()
        self.assertIn("Mon, Jun 15", labels)
        times = [label for label in labels if ":" in label]
        self.assertEqual((times[0], times[-1]), ("00:00", "00:00"))
        self.assertIn("12:00", times)

    def test_a_long_series_moves_by_week(self) -> None:
        page = self.page_with_a_result(self.month, self.month_scenario)
        intervals = self.ask_api(page, self.month, self.month_scenario)["dispatch_intervals"]
        view = page.locator("#view-range")
        following = page.get_by_role("button", name="Next")
        expect(view).to_have_text("2026-03-01 to 2026-03-31")

        page.get_by_label("Week", exact=True).check()
        expect(view).to_have_text("2026-03-15 to 2026-03-21")
        following.click()
        expect(view).to_have_text("2026-03-22 to 2026-03-28")
        labels = page.locator("#chart-charge .chart-label").all_text_contents()
        self.assertLessEqual({"Sun 22", "Sat 28", "Mar 2026"}, set(labels))
        page.press("#interval-input", "Home")
        expect(page.locator("#interval-time")).to_have_text("Sun 2026-03-22, 00:00 to 01:00")
        first = next(row for row in intervals if row["timestamp"].startswith("2026-03-22"))
        price = f"{first['market_price_eur_per_mwh']:g} EUR/MWh"
        expect(page.locator("#value-price")).to_have_text(price)

        # The last week ends with the series, and from there only the way back is left.
        following.click()
        expect(view).to_have_text("2026-03-25 to 2026-03-31")
        expect(following).to_be_disabled()
        expect(page.get_by_role("button", name="Previous")).to_be_focused()

    def test_a_view_with_averages_says_so(self) -> None:
        page = self.page_with_a_result(self.month, self.month_scenario)
        note = page.locator("#averages-note")
        expect(note).to_contain_text("an average over 2 hours")

        page.press("#interval-input", "Home")
        for _ in range(9):
            page.press("#interval-input", "ArrowRight")
        expect(page.locator("#interval-time")).to_have_text("Sun 2026-03-01, 18:00 to 20:00")
        rows = self.month["buffer"].decode().splitlines()[1:]
        prices = [float(row.split(",")[2]) for row in rows[18:20]]
        self.assertNotEqual(*prices)
        for name, price in {
            "value-price": sum(prices) / 2,
            "value-price-low": min(prices),
            "value-price-high": max(prices),
        }.items():
            with self.subTest(name):
                expect(page.locator(f"#{name}")).to_have_text(f"{price:g} EUR/MWh")

        page.get_by_label("Day", exact=True).check()
        expect(note).to_be_hidden()
        expect(page.locator("#value-price-low")).to_be_hidden()

    def test_the_cash_flow_has_a_bar_for_each_year(self) -> None:
        scenario = changed(self.scenario, "financial", capex_eur=600_000)
        page = self.page_with_a_result(scenario=scenario)
        financial = self.ask_api(page, scenario=scenario)["financial_summary"]
        flows = financial["cash_flows_eur"]
        chart = page.locator("#chart-cash")

        expect(chart.locator(".chart-bar")).to_have_count(len(flows))
        for kind in ("simple", "discounted"):
            years = f"{financial[f'{kind}_payback_years']:.1f} years"
            expect(chart).to_contain_text(f"{kind.capitalize()} payback {years}")
            expect(page.locator(f"#metric-{kind}-payback")).to_have_text(years)

        page.press("#year-input", "Home")
        expect(page.locator("#year-text")).to_have_text("Year 0, the investment")
        expect(page.locator("#value-cash-flow")).to_have_text("-600,000 EUR")
        page.press("#year-input", "End")
        expect(page.locator("#year-text")).to_have_text("Year 15")
        for name, value in {
            "cash-flow": flows[-1],
            "running-total": sum(flows),
            "discounted-total": financial["npv_eur"],
        }.items():
            with self.subTest(name):
                expect(page.locator(f"#value-{name}")).to_have_text(f"{value:,.0f} EUR")

    def test_a_table_holds_the_numbers_of_its_chart(self) -> None:
        page = self.page_with_a_result()
        interval = self.ask_api(page)["dispatch_intervals"][12]
        table = page.locator("#table-charge")
        expect(table).to_be_hidden()

        page.get_by_role("button", name="Table of the state of charge").click()

        rows = table.locator("tbody tr")
        expect(rows).to_have_count(24)
        expect(rows.nth(12).locator("th, td")).to_have_text(
            [
                "Mon 2026-06-15, 12:00 to 13:00",
                f"{interval['soc_start_kwh']:,g}",
                f"{interval['soc_end_kwh']:,g}",
            ]
        )

    def test_the_theme_is_remembered(self) -> None:
        def ground(page: Page) -> Any:
            return page.evaluate("getComputedStyle(document.body).backgroundColor")

        page = self.open_page(color_scheme="light")
        light = ground(page)

        page.get_by_label("Dark", exact=True).check()
        dark = ground(page)
        self.assertNotEqual(dark, light)
        page.reload()
        self.assertEqual(ground(page), dark)
        expect(page.get_by_label("Dark", exact=True)).to_be_checked()

        page.get_by_label("System", exact=True).check()
        self.assertEqual(ground(page), light)
        page.emulate_media(color_scheme="dark")
        self.assertEqual(ground(page), dark)

    def test_the_page_works_where_nothing_can_be_stored(self) -> None:
        denied = "get() { throw new DOMException('denied', 'SecurityError'); }"
        page = self.open_page(f"Object.defineProperty(window, 'localStorage', {{ {denied} }});")

        page.get_by_label("Dark", exact=True).check()
        expect(page.locator("html")).to_have_attribute("data-theme", "dark")
        page.click("#sample-button")

        expect(page.locator("#status-title")).to_have_text(COMPLETE, timeout=WAIT_MS)

    def test_the_page_is_not_wider_than_a_phone(self) -> None:
        # A name without a space cannot be broken into lines like other texts.
        long_name = changed(self.month_scenario, "dataset", name="N" * 200, source="S" * 200)
        for width in (390, 360):
            with self.subTest(width):
                page = self.open_page(viewport={"width": width, "height": 800})
                needed = "document.documentElement.scrollWidth"
                self.assertEqual(page.evaluate(needed), width)

                self.run_files(page, {**self.month, "name": f"{'f' * 200}.csv"}, long_name)
                expect(page.locator("#status-title")).to_have_text(COMPLETE, timeout=WAIT_MS)
                expect(page.locator("#run-inputs")).to_contain_text("N" * 200)
                self.assertEqual(page.evaluate(needed), width)

                for button in page.get_by_role("button", name="Table of the").all():
                    button.click()
                self.assertEqual(page.evaluate(needed), width)
                page.get_by_label("Week", exact=True).check()
                self.assertEqual(page.evaluate(needed), width)

    def test_an_answer_that_lacks_some_parts_is_shown_without_them(self) -> None:
        page = self.open_page()
        answer = self.ask_api(page)
        for part in ("inputs", "solver", "dispatch_input_sha256", "analysis_input_sha256"):
            del answer[part]
        page.route(DISPATCH, lambda route: route.fulfill(json=answer))

        self.run_files(page, self.hourly)

        expect(page.locator("#status-title")).to_have_text(COMPLETE)
        npv = f"{answer['financial_summary']['npv_eur']:,.0f} EUR"
        expect(page.locator("#metric-npv")).to_have_text(npv)
        expect(page.locator("#chart-cash .chart-bar")).to_have_count(16)
        for missing in (
            "run-inputs",
            "fact-data",
            "fact-economic",
            "fact-solver",
            "dispatch-hash",
            "analysis-hash",
            "download-dispatch",
        ):
            with self.subTest(missing):
                expect(page.locator(f"#{missing}")).to_be_hidden()
        self.assertNotRegex(page.inner_text("main"), r"undefined|null|NaN|\[object")

    def test_what_a_file_says_is_shown_as_text(self) -> None:
        markup = "<img src='x' onerror='document.title = 1'>"
        content = json.loads(self.scenario["buffer"])
        content["name"] = markup
        content["dataset"].update(name=markup, source=markup)
        scenario = upload(f"{markup}.json", json.dumps(content).encode())

        page = self.page_with_a_result(scenario=scenario)

        self.assertTrue(page.title().startswith(markup))
        for element in ("results-title", "status-detail", "scenario-file", "run-inputs"):
            with self.subTest(element):
                expect(page.locator(f"#{element}")).to_contain_text(markup)
        expect(page.locator("main img")).to_have_count(0)

    def test_a_warning_stands_above_the_figures(self) -> None:
        page = self.open_page()

        self.run_files(
            page, self.hourly, changed(self.scenario, "financial", discount_rate_fraction=8)
        )

        title = page.locator("#status-title")
        expect(title).to_have_text("Dispatch complete, with warnings", timeout=WAIT_MS)
        panel = page.locator("#warnings-panel")
        expect(panel).to_contain_text("discount_rate_fraction is 8")
        places = [
            element.evaluate("element => element.getBoundingClientRect().top")
            for element in (panel, page.locator("#metric-npv"))
        ]
        self.assertLess(*places)

    def test_a_hash_is_copied_whole(self) -> None:
        page = self.page_with_a_result(permissions=["clipboard-read", "clipboard-write"])
        whole = self.ask_api(page)["analysis_input_sha256"]
        self.assertEqual(page.inner_text("#analysis-hash"), whole[:12])

        button = page.get_by_role("button", name="Copy the analysis input hash")
        button.click()

        expect(button).to_have_text("Copied")
        self.assertEqual(page.evaluate("navigator.clipboard.readText()"), whole)

    def test_files_can_be_dropped(self) -> None:
        page = self.open_page()
        files = page.evaluate_handle(
            """([scenario, hourly]) => {
                const files = new DataTransfer();
                files.items.add(new File([hourly], "mine.csv"));
                files.items.add(new File([scenario], "mine.json"));
                return files;
            }""",
            [self.scenario["buffer"].decode(), self.hourly["buffer"].decode()],
        )

        page.dispatch_event("#scenario-input", "drop", {"dataTransfer": files})

        expect(page.locator("#scenario-file")).to_have_text("mine.json")
        expect(page.locator("#time-series-file")).to_have_text("mine.csv")
        page.click("#run-button")
        expect(page.locator("#status-title")).to_have_text(COMPLETE, timeout=WAIT_MS)

    def test_the_printed_report_is_the_result_without_the_form(self) -> None:
        page = self.page_with_a_result(script="window.print = () => { window.printed = true; };")
        page.get_by_role("button", name="Print").click()
        self.assertTrue(page.evaluate("window.printed"))

        page.emulate_media(media="print")

        for selector in (".topbar nav", "#dispatch-form", "#print-button", "#interval-input"):
            with self.subTest(selector):
                expect(page.locator(selector)).to_be_hidden()
        for selector in (
            "#results-title",
            "#metric-npv",
            "#chart-power",
            "#chart-cash",
            "#limitations-list",
            "#run-inputs",
        ):
            with self.subTest(selector):
                expect(page.locator(selector)).to_be_visible()
        whole = self.ask_api(page)["dispatch_input_sha256"]
        self.assertEqual(page.inner_text("#dispatch-hash"), whole)


if __name__ == "__main__":
    unittest.main()
