# Generated from a SIMULATED run; target path made portable for publication.
from pathlib import Path

from playwright.sync_api import sync_playwright


def test_regression_reproai():
    target_url = (Path(__file__).resolve().parents[2] / 'demo_site' / 'index.html').as_uri()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 1280, 'height': 720})
        try:
            page.goto(target_url, wait_until='domcontentloaded')
            page.locator('#add-headphones').first.click()
            page.locator('#add-keyboard').first.click()
            page.locator('#coupon-input').first.fill('SAVE20')
            page.locator('#apply-coupon-btn').first.click()
            page.locator('#remove-headphones').first.click()
            actual_total = page.locator('#total-value').inner_text().strip()
            expected_total = '$64.00'
            assert actual_total == expected_total, (
                f'Expected total {expected_total!r}, got {actual_total!r}'
            )
        finally:
            browser.close()
