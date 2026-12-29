from decimal import Decimal
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from verifier import parse_money, verify_cart_state, verify_page


def test_parse_money_returns_decimal():
    assert parse_money("$0.00") == Decimal("0.00")
    assert parse_money("$44.00") == Decimal("44.00")
    assert parse_money("-$36.00") == Decimal("-36.00")


def test_empty_cart_no_false_positive():
    result = verify_cart_state(
        {
            "items": [],
            "coupon_status": "",
            "subtotal_text": "$0.00",
            "discount_text": "-$0.00",
            "total_text": "$0.00",
        },
        item_removed=False,
    )
    assert result.bug_reproduced is False
    assert "empty" in result.details.lower()


def test_normal_cart_with_coupon_passes():
    result = verify_cart_state(
        {
            "items": [
                {"id": "headphones", "price_text": "$100.00 x 1 = $100.00", "qty_text": "1"},
                {"id": "keyboard", "price_text": "$80.00 x 1 = $80.00", "qty_text": "1"},
            ],
            "coupon_status": "Coupon SAVE20 applied (20% off).",
            "subtotal_text": "$180.00",
            "discount_text": "-$36.00",
            "total_text": "$144.00",
        },
        item_removed=False,
    )
    assert result.bug_reproduced is False
    assert result.expected == "$144.00"
    assert result.actual == "$144.00"


def test_stale_discount_detected_when_item_removed():
    result = verify_cart_state(
        {
            "items": [{"id": "keyboard", "price_text": "$80.00 x 1 = $80.00", "qty_text": "1"}],
            "coupon_status": "Coupon SAVE20 applied (20% off).",
            "subtotal_text": "$80.00",
            "discount_text": "-$36.00",
            "total_text": "$44.00",
        },
        item_removed=True,
    )
    assert result.bug_reproduced is True
    assert result.bug_name == "stale_discount_after_item_removal"
    assert result.expected == "$64.00"
    assert result.actual == "$44.00"


def test_stale_discount_without_item_removed_is_incomplete():
    result = verify_cart_state(
        {
            "items": [{"id": "keyboard", "price_text": "$80.00 x 1 = $80.00", "qty_text": "1"}],
            "coupon_status": "Coupon SAVE20 applied (20% off).",
            "subtotal_text": "$80.00",
            "discount_text": "-$36.00",
            "total_text": "$44.00",
        },
        item_removed=False,
    )
    assert result.bug_reproduced is False
    assert "incomplete" in result.details.lower()


def test_unrelated_total_mismatch_is_not_classified_as_stale_discount():
    # Discount matches expected ($16.00), but displayed total is wrong ($99.00 instead of $64.00)
    result = verify_cart_state(
        {
            "items": [{"id": "keyboard", "price_text": "$80.00 x 1 = $80.00", "qty_text": "1"}],
            "coupon_status": "Coupon SAVE20 applied (20% off).",
            "subtotal_text": "$80.00",
            "discount_text": "-$16.00",
            "total_text": "$99.00",
        },
        item_removed=True,
    )
    assert result.bug_reproduced is False
    assert result.bug_name is None
    assert "unrelated" in result.details.lower()


def test_missing_or_malformed_dom_data_raises_explicit_error():
    with pytest.raises(ValueError, match="subtotal_text"):
        verify_cart_state(
            {
                "items": [],
                "coupon_status": "",
                "subtotal_text": None,
                "discount_text": "-$0.00",
                "total_text": "$0.00",
            }
        )

    with pytest.raises(ValueError, match="Malformed monetary value"):
        verify_cart_state(
            {
                "items": [],
                "coupon_status": "",
                "subtotal_text": "N/A",
                "discount_text": "-$0.00",
                "total_text": "$0.00",
            }
        )

    with pytest.raises(ValueError, match="quantity"):
        verify_cart_state(
            {
                "items": [{"id": "keyboard", "price_text": "$80.00 x 1 = $80.00", "qty_text": ""}],
                "coupon_status": "",
                "subtotal_text": "$80.00",
                "discount_text": "-$0.00",
                "total_text": "$80.00",
            }
        )


def test_bug_detected_end_to_end_on_demo_site():
    url = Path("demo_site/index.html").resolve().as_uri()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(url, wait_until="domcontentloaded")

        # Empty cart -> no bug
        assert verify_page(page, item_removed=False).bug_reproduced is False

        # Add 2 items ($100 + $80 = $180) and apply SAVE20 ($36 off -> $144)
        page.locator("#add-headphones").click()
        page.locator("#add-keyboard").click()
        page.locator("#coupon-input").fill("SAVE20")
        page.locator("#apply-coupon-btn").click()

        normal = verify_page(page, item_removed=False)
        assert normal.bug_reproduced is False
        assert normal.expected == "$144.00"
        assert normal.actual == "$144.00"

        # Remove Headphones -> expected $64.00 ($80 - $16), actual buggy $44.00 ($80 - $36)
        page.locator("#remove-headphones").click()
        buggy = verify_page(page, item_removed=True)
        assert buggy.bug_reproduced is True
        assert buggy.bug_name == "stale_discount_after_item_removal"
        assert buggy.expected == "$64.00"
        assert buggy.actual == "$44.00"

        browser.close()
