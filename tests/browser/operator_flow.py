"""Run against a fresh local API instance with Playwright and Chromium."""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]


def verify(playwright, url):
    browser = playwright.chromium.launch(executable_path=shutil.which("chromium"), args=["--no-sandbox"])
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(url)

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def upload(kind):
        button("Manual scan").click()
        page.locator("#event").select_option(kind)
        page.locator("#file").set_input_files(ROOT / "examples/demo.png")
        button("Run recognition").click()
        expect(page.locator("#manual")).not_to_be_visible()

    expect(button("Start capture")).to_be_enabled()
    page.locator("#start").click()
    expect(page.locator("#state")).to_have_text("Running", timeout=10000)
    page.wait_for_function("document.querySelector('#preview').naturalWidth === 800")
    page.reload(wait_until="domcontentloaded")
    expect(page.locator("#state")).to_have_text("Running")
    expect(page.locator("#state")).to_have_text("Recording ended", timeout=20000)
    expect(page.locator("#rows tr")).to_have_count(2)
    expect(page.locator("#crossings")).to_have_text("2")
    expect(page.locator("#latest-status")).to_have_text("Needs review")
    button("Review passage").click()
    page.wait_for_function("document.querySelector('#evidence').naturalWidth > 0")
    page.locator("#plate").fill("ZZ99ZZ9999")
    page.locator("#note").fill("Test operator decision")
    button("Confirm plate and post fee").click()
    expect(page.locator("#review-error")).to_contain_text("Unknown registration")
    page.locator("#plate").fill("TS09CD4567")
    button("Confirm plate and post fee").click()
    expect(page.locator("#latest-amount")).to_have_text("₹220.00")
    page.locator("#rows").get_by_role("row").filter(has_text="KA01AB1234").get_by_role("button").click()
    expect(page.locator("#total")).to_have_text("₹585.00")
    button("Settle passage fees").click()
    button("Confirm simulated payment").click()
    expect(page.locator("#receipt")).to_contain_text("₹85.00")
    expect(page.locator("#dues")).to_have_text("₹0.00")
    expect(page.locator("#total")).to_have_text("₹500.00")
    button("Close account").click()
    upload("parking_entry")
    expect(page.locator("#latest-kind")).to_have_text("Parking entry")
    upload("parking_exit")
    expect(page.locator("#latest-kind")).to_have_text("Parking exit")
    expect(page.locator("#latest-amount")).to_have_text("₹20.00")
    button("Needs review").click()
    expect(page.locator("#rows")).to_contain_text("No passages")
    button("All events").click()
    expect(page.locator("#rows tr")).to_have_count(4)
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    button("View vehicle account").click()
    expect(page.locator("#total")).to_have_text("₹520.00")
    page.keyboard.press("Escape")
    page.set_viewport_size({"width": 1440, "height": 900})
    assert not errors, errors
    print("Desktop and mobile OK. Capture/reload, two model decisions, unknown-plate recovery, bus toll correction, account, settlement, parking entry/exit and filters passed.")
    browser.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "gativision.api:app", "--port", str(port), "--log-level", "warning"],
            cwd=ROOT, env={**os.environ, "GATIVISION_DB": folder + "/db", "OPENBLAS_NUM_THREADS": "1"}
        )
        try:
            for _ in range(100):
                if server.poll() is not None:
                    raise RuntimeError("API exited during startup")
                try:
                    with urlopen(url + "/lane", timeout=1):
                        break
                except OSError:
                    time.sleep(0.1)
            with sync_playwright() as playwright:
                verify(playwright, url)
        finally:
            server.terminate()
            server.wait(timeout=15)
