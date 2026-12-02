"""Exercise the local benchmark workbench against its real API and k6 executable."""

import json
from pathlib import Path
import shutil
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def main():
    output = ROOT / ".runtime/browser"
    output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=shutil.which("chromium"),
            headless=True,
            args=["--no-sandbox"],
        )
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto("http://127.0.0.1:8000/benchmark")
        page.wait_for_function(
            "document.querySelector('#k6-status').textContent === 'K6 BEREIT'"
        )
        assert page.locator("#lab-state tr").count() == 5
        page.screenshot(path=str(output / "workbench.png"), full_page=True)

        previous_id = None

        def finish():
            nonlocal previous_id
            page.wait_for_function(
                "previous => document.querySelector('#lab-job').dataset.jobId && document.querySelector('#lab-job').dataset.jobId !== previous",
                arg=previous_id,
            )
            previous_id = page.locator("#lab-job").get_attribute("data-job-id")
            page.wait_for_function(
                "document.querySelector('#lab-job-status').textContent === 'COMPLETED' || document.querySelector('#lab-job-status').textContent === 'FAILED'",
                timeout=120000,
            )
            assert page.locator("#lab-job-status").inner_text() == "COMPLETED", (
                page.locator("#lab-job-result").inner_text()
            )
            page.wait_for_function(
                "!document.querySelector('#fixture-form button').disabled"
            )

        # Append our own fixture batch; no destructive reset of existing user fixtures.
        page.locator("#fixture-form [name=count]").select_option("100")
        page.locator("#fixture-form button").click()
        finish()
        page.locator("#suite-form [name=insertCount]").select_option("100")
        page.locator("#suite-form [name=iterations]").fill("2")
        page.locator("#suite-form [name=vus]").fill("1")
        page.locator("#start-suite").click()
        finish()
        assert page.locator(".lab-phase").count() == 2
        assert page.locator(".operation-comparison").count() == 20
        page.locator("#comparison-metric").select_option("totalMs")
        page.locator("#comparison-stat").select_option("p99")
        assert page.locator("#comparison-stat").input_value() == "p99"
        page.locator("#comparison-metric").select_option("databaseMs")
        page.locator("#comparison-stat").select_option("mean")
        page.screenshot(path=str(output / "workbench-results.png"), full_page=True)
        with page.expect_download() as download:
            page.locator("#download-history").click()
        download.value.save_as(str(output / "workbench-history.json"))
        history = json.loads((output / "workbench-history.json").read_text())
        assert history[0]["status"] == "completed"
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
            "Workbench overflows on mobile"
        )
        page.screenshot(path=str(output / "workbench-mobile.png"))
        # The query runner lives on the data model view and uses the same fixtures.
        page.goto("http://127.0.0.1:8000/#models")
        page.set_viewport_size({"width": 1440, "height": 1000})
        assert page.locator("[data-preset]").count() == 10
        page.locator('[data-preset="find_related"]').click()
        assert "$lookup" in page.locator("#custom-mongoRef").input_value()
        page.get_by_role("button", name="Alle drei ausführen", exact=True).click()
        page.wait_for_function(
            "[...document.querySelectorAll('.runner-result')].every(r => r.textContent.includes(' ms'))",
            timeout=60000,
        )
        assert not page.locator(".runner-error").count()
        page.locator("#custom-sql").fill("SELECT COUNT(*) AS count FROM captures")
        page.locator("#custom-sql").press("Control+Enter")
        page.wait_for_function(
            "document.querySelector('#result-postgres th')?.textContent === 'count'"
        )
        page.reload()
        page.wait_for_selector("[data-preset]")
        assert (
            page.locator("#custom-sql").input_value()
            == "SELECT COUNT(*) AS count FROM captures"
        )
        page.screenshot(path=str(output / "runner.png"), full_page=True)
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
            "Data model view overflows on mobile"
        )
        assert not errors, errors
        browser.close()
        print(
            "Workbench browser checks passed: fixtures, real k6, charts, export, query runner, shortcut, drafts, mobile."
        )


if __name__ == "__main__":
    main()
