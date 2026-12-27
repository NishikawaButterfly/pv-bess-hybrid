from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import unittest
import unittest.mock
from collections.abc import Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from pv_bess.dispatch import optimize_dispatch
from pv_bess.models import MODEL_VERSION, SCHEMA_VERSION, DispatchResult, Scenario


def _api_test_stack_available() -> bool:
    if any(find_spec(name) is None for name in ("fastapi", "httpx")):
        return False
    return any(find_spec(name) is not None for name in ("python_multipart", "multipart"))


_API_STACK_AVAILABLE = _api_test_stack_available()

# The API stack is optional, and the Windows smoke job runs this suite on the kernel alone.
# TestClient and create_app exist only when the stack is installed, and pv_bess.api imports
# FastAPI, so every class below needs skipUnless(_API_STACK_AVAILABLE): a class without it
# errors in a kernel-only run instead of skipping.
if _API_STACK_AVAILABLE:
    from fastapi.testclient import TestClient

    from pv_bess.api import create_app


@unittest.skipUnless(_API_STACK_AVAILABLE, "the optional API dependencies are not installed")
class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.sample = Path(__file__).resolve().parents[1] / "sample-data" / "scenario.json"
        cls.client = TestClient(create_app())

    def _files(
        self,
        scenario_bytes: bytes | None = None,
        time_series_bytes: bytes | None = None,
    ) -> dict[str, tuple[str, bytes, str]]:
        if scenario_bytes is None:
            scenario_bytes = self.sample.read_bytes()
        if time_series_bytes is None:
            time_series_bytes = self.sample.with_name("hourly.csv").read_bytes()
        return {
            "scenario": ("scenario.json", scenario_bytes, "application/json"),
            "time_series": ("hourly.csv", time_series_bytes, "text/csv"),
        }

    def test_health_reports_kernel_and_solver_versions(self) -> None:
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["schema_version"], SCHEMA_VERSION)
        self.assertEqual(payload["model_version"], MODEL_VERSION)
        self.assertEqual(payload["solver_interface_name"], "scipy.optimize.milp")
        self.assertRegex(payload["solver_interface_version"], r"^\d+\.\d+")
        self.assertEqual(payload["solver_backend_name"], "HiGHS")

    def test_dispatch_returns_the_summary_the_cli_writes(self) -> None:
        response = self.client.post("/api/v1/dispatch", files=self._files())
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(
            payload["dispatch_input_sha256"],
            "cc799fc8bd305c7638c331d3edeff725779797d2e0e69706f5d967438fc004c7",
        )
        self.assertEqual(
            payload["analysis_input_sha256"],
            "e0894bcdc5efd26bf1e8dbe64f759f053b68bba6471491cd5be61ec593288749",
        )
        self.assertEqual(payload["solver"]["phases"]["economic"]["status"], "optimal")
        self.assertEqual(payload["solver"]["phases"]["refinement"]["status"], "optimal")
        self.assertAlmostEqual(payload["dispatch_summary"]["pv_energy_mwh"], 40.2)
        self.assertAlmostEqual(payload["dispatch_summary"]["equivalent_full_cycles"], 0.45)
        self.assertEqual(payload["financial_summary"]["npv_eur"], -3_818_737.079619)
        self.assertEqual(payload["financial_summary"]["lcos_eur_per_mwh"], 265.973536)
        self.assertEqual(payload["financial_summary"]["warnings"], [])

    def test_percentage_like_discount_rate_warning_reaches_the_api(self) -> None:
        scenario = json.loads(self.sample.read_text(encoding="utf-8"))
        scenario["financial"]["discount_rate_fraction"] = 8
        response = self.client.post(
            "/api/v1/dispatch",
            files=self._files(json.dumps(scenario).encode("utf-8")),
        )
        # A warning, not a rejection: the response is a complete 200 result.
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        warnings = payload["financial_summary"]["warnings"]
        self.assertEqual(len(warnings), 1)
        self.assertIn("discount_rate_fraction", warnings[0])
        self.assertIn("800%", warnings[0])

    def test_percentage_like_opex_escalation_warning_reaches_the_api(self) -> None:
        scenario = json.loads(self.sample.read_text(encoding="utf-8"))
        scenario["financial"]["annual_opex_escalation_fraction"] = 1
        response = self.client.post(
            "/api/v1/dispatch",
            files=self._files(json.dumps(scenario).encode("utf-8")),
        )
        # A warning, not a rejection: the response is a complete 200 result.
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        warnings = payload["financial_summary"]["warnings"]
        self.assertEqual(len(warnings), 1)
        self.assertIn("annual_opex_escalation_fraction", warnings[0])
        self.assertIn("100%", warnings[0])

    def test_dispatch_includes_the_interval_series_for_charting(self) -> None:
        response = self.client.post("/api/v1/dispatch", files=self._files())
        self.assertEqual(response.status_code, 200)
        intervals = response.json()["dispatch_intervals"]
        self.assertEqual(len(intervals), 24)
        first = intervals[0]
        self.assertEqual(first["timestamp"], "2026-06-15T00:00:00+00:00")
        self.assertEqual(first["interval_hours"], 1.0)
        self.assertEqual(first["pv_power_kw"], 0.0)
        self.assertEqual(first["market_price_eur_per_mwh"], 45.0)
        for key in (
            "pv_export_kw",
            "pv_charge_kw",
            "grid_charge_kw",
            "battery_export_kw",
            "grid_export_kw",
            "curtailed_pv_kw",
            "soc_start_kwh",
            "soc_end_kwh",
            "market_value_eur",
            "import_fee_eur",
            "degradation_cost_eur",
            "net_operating_value_eur",
        ):
            self.assertIn(key, first)
        for item in intervals:
            self.assertAlmostEqual(
                item["grid_export_kw"], item["pv_export_kw"] + item["battery_export_kw"]
            )

    def test_dispatch_has_the_import_fee_of_each_interval(self) -> None:
        scenario = json.loads(self.sample.read_text(encoding="utf-8"))
        scenario["grid"].update(
            import_limit_kw=5_000, allow_grid_charging=True, import_fee_eur_per_mwh=8
        )
        response = self.client.post(
            "/api/v1/dispatch", files=self._files(json.dumps(scenario).encode("utf-8"))
        )
        self.assertEqual(response.status_code, 200)
        fees = [item["import_fee_eur"] for item in response.json()["dispatch_intervals"]]
        self.assertGreater(sum(fees), 0)
        for item, fee in zip(response.json()["dispatch_intervals"], fees, strict=True):
            self.assertAlmostEqual(fee, item["grid_charge_kw"] * 8 / 1_000)

    def test_defective_files_are_rejected_with_400(self) -> None:
        escaping = json.loads(self.sample.read_text(encoding="utf-8"))
        escaping["time_series_csv"] = "../outside.csv"
        header = b"timestamp,pv_power_kw,market_price_eur_per_mwh\n"
        sample = self.sample.read_bytes()
        too_large = sample.replace(b'"capex_eur": 5000000', b'"capex_eur": 1' + b"0" * 400)
        cases = (
            ("malformed scenario JSON", b"{", None, "invalid scenario JSON"),
            (
                "escaping time series path",
                json.dumps(escaping).encode("utf-8"),
                None,
                "stay inside",
            ),
            ("wrong CSV header", None, b"a,b,c\n1,2,3\n", "header must be exactly"),
            ("invalid CSV row", None, header + b"not-a-timestamp,0,10\n", "invalid CSV row 2"),
            ("JSON nested too deeply", b"[" * 900_000, None, "invalid scenario JSON"),
            ("number out of range", too_large, None, "invalid scenario JSON: the number"),
            ("scenario in UTF-16", "{}".encode("utf-16"), None, "the scenario is not UTF-8 text"),
            ("CSV in UTF-16", None, "a,b".encode("utf-16"), "the time series is not UTF-8 text"),
            ("long CSV field", None, header + b"1" * 200_000, "invalid CSV: field larger"),
        )
        for label, scenario_bytes, time_series_bytes, message in cases:
            with self.subTest(label):
                response = self.client.post(
                    "/api/v1/dispatch",
                    files=self._files(scenario_bytes, time_series_bytes),
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn(message, response.json()["detail"])

    def test_the_declared_name_of_the_csv_is_checked_but_no_such_file_is_made(self) -> None:
        payload = json.loads(self.sample.read_text(encoding="utf-8"))
        for name in ("a" * 300 + ".csv", ".", "scenario.json/prices.csv", "prices?.csv"):
            with self.subTest(name[:30]):
                payload["time_series_csv"] = name
                response = self.client.post(
                    "/api/v1/dispatch",
                    files=self._files(json.dumps(payload).encode("utf-8")),
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(len(response.json()["dispatch_intervals"]), 24)

    def test_bad_scenario_value_is_rejected_with_422(self) -> None:
        payload = json.loads(self.sample.read_text(encoding="utf-8"))
        payload["battery"]["minimum_soc_fraction"] = 0.99
        response = self.client.post(
            "/api/v1/dispatch",
            files=self._files(json.dumps(payload).encode("utf-8")),
        )
        self.assertEqual(response.status_code, 422)
        self.assertIn("minimum_soc_fraction", response.json()["detail"])

    def test_terminal_soc_precondition_is_rejected_before_any_solve(self) -> None:
        payload = json.loads(self.sample.read_text(encoding="utf-8"))
        payload["battery"]["terminal_soc_fraction"] = 0.6
        with unittest.mock.patch("pv_bess.api.optimize_dispatch") as solver:
            response = self.client.post(
                "/api/v1/dispatch",
                files=self._files(json.dumps(payload).encode("utf-8")),
            )
        self.assertEqual(response.status_code, 422)
        self.assertIn("terminal SOC to equal initial SOC", response.json()["detail"])
        self.assertEqual(solver.call_count, 0)

    def test_oversized_scenario_upload_is_rejected_with_413(self) -> None:
        response = self.client.post(
            "/api/v1/dispatch",
            files=self._files(scenario_bytes=b"x" * 1_000_001),
        )
        self.assertEqual(response.status_code, 413)
        self.assertIn("exceeds", response.json()["detail"])

    def _send_in_pieces(self, content: bytes, *, declared: bool) -> tuple[int, int]:
        """Send a CSV in pieces of 1 MB; return the status and how many the API took."""

        upload = self.client.build_request(
            "POST", "/api/v1/dispatch", files=self._files(time_series_bytes=content)
        )
        body = upload.read()
        pieces = [body[start : start + 1_000_000] for start in range(0, len(body), 1_000_000)]
        headers = {"content-type": upload.headers["content-type"]}
        if declared:
            headers["content-length"] = str(len(body))
        taken = 0
        status = 0

        async def receive() -> dict[str, Any]:
            nonlocal taken
            taken += 1
            more = taken < len(pieces)
            return {"type": "http.request", "body": pieces[taken - 1], "more_body": more}

        async def send(message: dict[str, Any]) -> None:
            nonlocal status
            status = message.get("status", status)

        scope = {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/dispatch",
            "query_string": b"",
            "headers": [(key.encode(), value.encode()) for key, value in headers.items()],
        }
        asyncio.run(create_app()(scope, receive, send))
        return status, taken

    def test_an_upload_far_above_the_limits_is_refused_before_it_has_arrived(self) -> None:
        # The files of a form are written to disk as they arrive, before the endpoint runs.
        content = b"1" * 60_000_000

        self.assertEqual(self._send_in_pieces(content, declared=True), (413, 0))
        status, taken = self._send_in_pieces(content, declared=False)
        self.assertEqual(status, 413)
        self.assertLessEqual(taken, 28)

    def test_a_request_within_the_limits_of_its_files_is_not_too_large(self) -> None:
        # Both files are at their limit, and the run is refused for the content of the CSV.
        response = self.client.post(
            "/api/v1/dispatch",
            files=self._files(
                scenario_bytes=self.sample.read_bytes().ljust(1_000_000),
                time_series_bytes=b"a\n".ljust(25_000_000),
            ),
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("CSV header must be exactly", response.json()["detail"])

    def test_missing_upload_is_rejected_with_422(self) -> None:
        files = self._files()
        del files["time_series"]
        response = self.client.post("/api/v1/dispatch", files=files)
        self.assertEqual(response.status_code, 422)


@unittest.skipUnless(_API_STACK_AVAILABLE, "the optional API dependencies are not installed")
class ServerLimitTests(unittest.TestCase):
    """A run takes a processor and much memory, so a server bounds their number and length."""

    def setUp(self) -> None:
        sample = Path(__file__).resolve().parents[1] / "sample-data" / "scenario.json"
        self.scenario = sample.read_bytes()
        self.time_series = sample.with_name("hourly.csv").read_bytes()

    def _client(self, **settings: str) -> Any:
        others = {k: v for k, v in os.environ.items() if not k.startswith("PV_BESS_MAX_")}
        with unittest.mock.patch.dict("os.environ", {**others, **settings}, clear=True):
            return TestClient(create_app(), raise_server_exceptions=False)

    def _run(self, client: Any, **files: bytes) -> Any:
        uploads = {"scenario": self.scenario, "time_series": self.time_series, **files}
        return client.post("/api/v1/dispatch", files=uploads)

    @contextmanager
    def _runs_in_progress(self, client: Any, number: int) -> Iterator[list[Future[Any]]]:
        """Hold a number of runs inside the solver for as long as the block lasts."""

        entered = threading.Semaphore(0)
        leave = threading.Event()

        def held(scenario: Scenario) -> DispatchResult:
            entered.release()
            leave.wait(10)
            return optimize_dispatch(scenario)

        with (
            unittest.mock.patch("pv_bess.api.optimize_dispatch", held),
            ThreadPoolExecutor(number) as pool,
        ):
            runs = [pool.submit(self._run, client) for _ in range(number)]
            try:
                for _ in runs:
                    self.assertTrue(entered.acquire(timeout=10), "a run did not start")
                yield runs
            finally:
                leave.set()

    def test_a_run_above_the_limit_is_refused_until_another_has_ended(self) -> None:
        for limit, settings in ((1, {}), (2, {"PV_BESS_MAX_CONCURRENT_RUNS": "2"})):
            with self.subTest(limit=limit):
                client = self._client(**settings)
                with self._runs_in_progress(client, limit) as runs:
                    started = time.monotonic()
                    refused = self._run(client)
                    self.assertLess(time.monotonic() - started, 1, "refused, and not queued")
                    self.assertEqual(refused.status_code, 503)
                    self.assertIn("too many runs are in progress", refused.json()["detail"])
                    self.assertGreater(int(refused.headers["Retry-After"]), 0)
                    self.assertEqual(client.get("/health").status_code, 200)

                self.assertEqual([run.result().status_code for run in runs], [200] * limit)
                self.assertEqual(self._run(client).status_code, 200)

    def test_a_run_that_fails_leaves_its_place_to_another(self) -> None:
        client = self._client()
        failures: dict[int, dict[str, bytes]] = {
            400: {"time_series": b"time,power,price\n"},
            413: {"scenario": b"{}".ljust(1_000_001)},
            422: {
                "scenario": self.scenario.replace(
                    b'"project_life_years": ', b'"project_life_years": 9'
                )
            },
        }
        for status, files in failures.items():
            with self.subTest(status=status):
                self.assertEqual(self._run(client, **files).status_code, status)
                self.assertEqual(self._run(client).status_code, 200)

        with unittest.mock.patch("pv_bess.api.optimize_dispatch", side_effect=RuntimeError):
            self.assertEqual(self._run(client).status_code, 500)
        self.assertEqual(self._run(client).status_code, 200)

    def test_a_horizon_above_the_limit_is_refused_before_the_solve(self) -> None:
        with unittest.mock.patch("pv_bess.api.optimize_dispatch") as solve:
            refused = self._run(self._client(PV_BESS_MAX_INTERVALS="23"))

        self.assertEqual(refused.status_code, 413)
        self.assertIn("has 24 intervals and this server accepts 23", refused.json()["detail"])
        solve.assert_not_called()
        self.assertEqual(self._run(self._client(PV_BESS_MAX_INTERVALS="24")).status_code, 200)

    def test_a_limit_has_to_be_a_whole_number_above_zero(self) -> None:
        for name in ("PV_BESS_MAX_CONCURRENT_RUNS", "PV_BESS_MAX_INTERVALS"):
            for value in ("0", "-1", "1.5", "many"):
                with self.subTest(name=name, value=value), self.assertRaisesRegex(ValueError, name):
                    self._client(**{name: value})
            with self.subTest(name=name, value="empty, as if it were not set"):
                self.assertEqual(self._run(self._client(**{name: ""})).status_code, 200)


@unittest.skipUnless(_API_STACK_AVAILABLE, "the optional API dependencies are not installed")
class WebDirectoryOverrideTests(unittest.TestCase):
    def test_environment_override_wins(self) -> None:
        import pv_bess.api as api_module

        with unittest.mock.patch.dict("os.environ", {"PV_BESS_WEB_DIR": "/somewhere/else"}):
            self.assertEqual(api_module._resolve_web_directory(), Path("/somewhere/else"))

    def test_the_page_is_part_of_the_package(self) -> None:
        import pv_bess.api as api_module

        with unittest.mock.patch.dict("os.environ", clear=False):
            os.environ.pop("PV_BESS_WEB_DIR", None)
            resolved = api_module._resolve_web_directory()
        self.assertEqual(resolved, Path(api_module.__file__).resolve().parent / "web")
        self.assertEqual(
            {path.relative_to(resolved).as_posix() for path in resolved.rglob("*.*")},
            {
                "app.js",
                "charts.js",
                "dom.js",
                "downloads.js",
                "favicon.svg",
                "format.js",
                "index.html",
                "panels.js",
                "result.js",
                "sample/hourly.csv",
                "sample/scenario.json",
                "series.js",
                "styles.css",
                "theme.js",
            },
        )


@unittest.skipUnless(_API_STACK_AVAILABLE, "the optional API dependencies are not installed")
class WebPageTests(unittest.TestCase):
    """The bundled static page rides on the API app without shadowing it."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(create_app())

    def test_root_serves_the_dispatch_page(self) -> None:
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/html", response.headers["content-type"])
        self.assertIn("PV-BESS dispatch explorer", response.text)
        self.assertIn("app.js", response.text)

    def test_static_assets_are_served_with_usable_types(self) -> None:
        for path, expected_type, marker in (
            ("/app.js", "javascript", "/api/v1/dispatch"),
            ("/theme.js", "javascript", "localStorage"),
            ("/styles.css", "text/css", ".chart-svg"),
            ("/favicon.svg", "image/svg+xml", "<svg"),
        ):
            with self.subTest(path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertIn(expected_type, response.headers["content-type"])
                self.assertIn(marker, response.text)

    def test_the_sample_of_the_page_is_that_of_the_repository(self) -> None:
        sample_data = Path(__file__).resolve().parents[1] / "sample-data"
        for name in ("scenario.json", "hourly.csv"):
            with self.subTest(name):
                response = self.client.get(f"/sample/{name}")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.content, (sample_data / name).read_bytes())

    def test_a_browser_does_not_mix_two_versions_of_the_page(self) -> None:
        # Each file is asked for again, and one that is the same costs an empty answer.
        for path in ("/", "/app.js", "/styles.css"):
            with self.subTest(path):
                first = self.client.get(path)
                self.assertEqual(first.headers.get("cache-control"), "no-cache")
                again = self.client.get(path, headers={"If-None-Match": first.headers["etag"]})
                self.assertEqual((again.status_code, again.content), (304, b""))
                self.assertEqual(again.headers.get("cache-control"), "no-cache")

    def test_static_mount_does_not_shadow_health_or_the_api(self) -> None:
        health = self.client.get("/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["status"], "ok")
        # A bare POST must reach FastAPI's upload validation (422 with details),
        # not the static file tree (405 without them).
        dispatch = self.client.post("/api/v1/dispatch")
        self.assertEqual(dispatch.status_code, 422)
        self.assertIn("detail", dispatch.json())

    def test_the_page_says_which_data_must_not_be_sent(self) -> None:
        page = " ".join(self.client.get("/").text.split())
        self.assertIn("invented data, and not those of a real project", page)

    def test_a_page_of_another_site_cannot_read_an_answer(self) -> None:
        origin = {"Origin": "https://example.com"}
        asked = {**origin, "Access-Control-Request-Method": "POST"}
        for response in (
            self.client.get("/health", headers=origin),
            self.client.post("/api/v1/dispatch", headers=origin),
            self.client.options("/api/v1/dispatch", headers=asked),
        ):
            allowed = [name for name in response.headers if name.startswith("access-control")]
            self.assertEqual(allowed, [])

    def test_unknown_path_is_a_plain_404(self) -> None:
        response = self.client.get("/no-such-page")
        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
