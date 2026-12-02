"""Optional Playwright acceptance check. Needs server, MongoDB and a Chromium executable."""

import json
from pathlib import Path
import shutil
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / ".runtime" / "browser"
OUTPUT.mkdir(parents=True, exist_ok=True)


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=shutil.which("chromium"),
            headless=True,
            args=["--no-sandbox"],
        )
        page = browser.new_page(
            viewport={"width": 1440, "height": 1100}, device_scale_factor=1
        )
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto("http://127.0.0.1:8000")
        page.wait_for_function(
            "document.querySelector('#measurement-count').textContent !== '—'"
        )
        page.screenshot(path=str(OUTPUT / "dashboard.png"), full_page=True)
        assert page.locator("#growth-table tr").count() == 5
        page.locator('#result-table tr[data-operation="find_sorted"]').click()
        assert (
            page.locator("#growth-title").inner_text()
            == "Find mit Filter, Projektion und Sortierung"
        )
        page.locator("#chart-size").select_option("100")
        assert page.locator("#result-table tr").count() == 9
        # Exercise the actual background benchmark; its run is stored separately
        # as results/local-<run_id>.json and selected once it completes.
        page.locator("#scale").select_option("100")
        page.locator("#repeats").select_option("1")
        page.get_by_role("button", name="Benchmark starten").click()
        page.wait_for_function(
            "document.querySelector('#job-state').textContent.includes('Abgeschlossen')",
            timeout=60000,
        )
        assert page.locator("#measurement-count").inner_text() == "45"
        local_run = page.locator("#run-select").input_value()
        assert local_run.startswith("local-")
        assert page.locator("#run-select option").first.get_attribute("value") in (
            "reference",
            "latest",
        )
        assert not page.locator("#run-button").is_disabled()
        page.get_by_role("button", name="Sammlung", exact=True).click()
        page.wait_for_selector("[data-select]")
        page.get_by_role("button", name="Pokémon hinzufügen", exact=True).click()
        page.locator("#nickname").fill("Browser-Check")
        page.locator("#level").fill("100")
        page.get_by_role("button", name="Speichern", exact=True).click()
        page.wait_for_selector("#capture-dialog", state="hidden")
        detail = page.locator("#capture-detail")
        page.locator("[data-select]", has_text="Browser-Check").click()
        detail.get_by_role("heading", name="Browser-Check", exact=True).wait_for()
        assert '"nickname": "Browser-Check"' in detail.locator("pre").inner_text()
        detail.get_by_role("button", name="Bearbeiten", exact=True).click()
        page.locator("#nickname").fill("Browser-Edited")
        page.get_by_role("button", name="Speichern", exact=True).click()
        page.wait_for_selector("#capture-dialog", state="hidden")
        detail.get_by_role("heading", name="Browser-Edited", exact=True).wait_for()
        page.once("dialog", lambda dialog: dialog.accept())
        detail.get_by_role("button", name="Browser-Edited löschen", exact=True).click()
        page.locator("[data-select]", has_text="Browser-Edited").wait_for(
            state="detached"
        )
        page.locator("#collection-variant").select_option("mongo_referenced")
        page.wait_for_function("document.querySelectorAll('[data-select]').length > 0")
        page.screenshot(path=str(OUTPUT / "collection.png"), full_page=True)
        page.set_viewport_size({"width": 390, "height": 844})
        page.screenshot(path=str(OUTPUT / "mobile.png"), full_page=True)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
            "Mobile horizontal overflow"
        )
        page.set_viewport_size({"width": 1440, "height": 900})
        page.goto("http://127.0.0.1:8000/slides")
        assert page.locator(".slide").count() == 27
        page.keyboard.press("ArrowRight")
        assert page.locator("#slide-count").inner_text() == "02 / 27"
        page.keyboard.press("n")
        assert page.locator("#speaker-notes").is_visible()
        page.keyboard.press("n")
        page.keyboard.press("o")
        assert page.locator(".overview-card").count() == 27
        page.locator('.overview-card[data-index="16"]').click()
        assert page.locator("#slide-count").inner_text() == "17 / 27"
        assert page.locator("#write-chart .chart-line").count() == 5
        page.screenshot(path=str(OUTPUT / "slides-results.png"))
        page.locator("#write-size").select_option("100")
        # Inspect every slide for horizontal overflow on a 1440x900 projector.
        overflow = []
        for index in range(27):
            page.evaluate("index => show(index)", index)
            if page.evaluate("document.documentElement.scrollWidth > innerWidth"):
                overflow.append(index + 1)
        assert not overflow, f"Slides overflow horizontally: {overflow}"
        page.evaluate("show(0)")
        page.screenshot(path=str(OUTPUT / "slides-cover.png"))
        page.pdf(
            path=str(OUTPUT / "presentation.pdf"),
            prefer_css_page_size=True,
            print_background=True,
        )
        import re

        assert (
            len(
                re.findall(
                    rb"/Type /Page\b", (OUTPUT / "presentation.pdf").read_bytes()
                )
            )
            == 27
        )
        page.emulate_media(media="print")
        clipped = page.evaluate("""() => [...document.querySelectorAll('.slide')].flatMap((slide, i) => {
          const box = slide.getBoundingClientRect();
          const visible = [...slide.children].filter(e => getComputedStyle(e).display !== 'none' && getComputedStyle(e).position !== 'absolute');
          return visible.some(e => e.getBoundingClientRect().bottom > box.bottom - 10) ? [i + 1] : [];
        })""")
        assert not clipped, f"Print content clipped on slides: {clipped}"
        page.emulate_media(media="screen")
        # Direct file loading must work with no HTTP server or external requests.
        page.goto((ROOT / "web/slides.html").as_uri())
        page.evaluate("show(17)")
        assert page.locator("#read-chart .chart-line").count() == 5
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
        (OUTPUT / "checks.json").write_text(
            json.dumps(
                {
                    "status": "passed",
                    "slides": 27,
                    "javascript_errors": errors,
                    "checks": [
                        "dashboard charts",
                        "benchmark job via UI",
                        "Mongo UI CRUD",
                        "referenced collection",
                        "mobile layout",
                        "slide navigation",
                        "notes",
                        "overview",
                        "offline deck",
                        "27-page print PDF without clipping",
                    ],
                },
                indent=2,
            )
        )
        browser.close()
        # Keep the check's one-size run out of the dashboard's run list.
        for suffix in (".json", ".csv"):
            (ROOT / "results" / (local_run + suffix)).unlink(missing_ok=True)
        print("Browser acceptance checks passed. Artifacts:", OUTPUT)


if __name__ == "__main__":
    main()
