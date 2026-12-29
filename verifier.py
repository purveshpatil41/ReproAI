from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re
from typing import Any

from playwright.sync_api import Page

from schemas import VerificationResult

CENT = Decimal("0.01")
COUPON_RATES: dict[str, Decimal] = {
    "SAVE20": Decimal("0.20"),
}


def _q(amount: Decimal) -> Decimal:
    """Quantize a Decimal monetary value to 2 decimal places."""
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def parse_money(text: str | None) -> Decimal:
    """Parse currency strings like '$44.00' or '-$36.00' into a quantized Decimal."""
    if text is None or not isinstance(text, str) or not text.strip():
        raise ValueError("Missing or empty monetary value")

    cleaned = text.strip().replace(",", "")
    match = re.fullmatch(r"(-?)\$\s*(\d+(?:\.\d{1,2})?)", cleaned)
    if not match:
        raise ValueError(f"Malformed monetary value: {text!r}")

    sign = -1 if match.group(1) == "-" else 1
    try:
        return _q(Decimal(match.group(2)) * sign)
    except InvalidOperation as exc:
        raise ValueError(f"Invalid decimal monetary value: {text!r}") from exc


def parse_discount_magnitude(text: str | None) -> Decimal:
    """Parse '#discount-value' (e.g. '-$36.00' or '-$0.00') into a non-negative Decimal."""
    parsed = parse_money(text)
    return abs(parsed)


def parse_quantity(value: Any) -> int:
    """Parse an integer item quantity without silently defaulting invalid values."""
    if value is None or isinstance(value, bool):
        raise ValueError(f"Missing or invalid quantity: {value!r}")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return int(value.strip())
        except ValueError as exc:
            raise ValueError(f"Malformed quantity: {value!r}") from exc
    raise ValueError(f"Malformed quantity: {value!r}")


def parse_unit_price(item: dict[str, Any]) -> Decimal:
    """Extract a quantized Decimal unit price from string or numeric item fields."""
    if "price_text" in item:
        raw = item["price_text"]
        if raw is None or not isinstance(raw, str) or not raw.strip():
            raise ValueError("Missing or empty item price_text")
        match = re.search(r"\$(\d+(?:\.\d{1,2})?)", raw.replace(",", ""))
        if not match:
            raise ValueError(f"Malformed item price_text: {raw!r}")
        return _q(Decimal(match.group(1)))

    if "price" in item and item["price"] is not None and not isinstance(item["price"], bool):
        try:
            return _q(Decimal(str(item["price"])))
        except InvalidOperation as exc:
            raise ValueError(f"Malformed item price: {item['price']!r}") from exc

    raise ValueError(f"Missing item price in {item!r}")


def _detect_applied_coupon(coupon_status: str) -> str | None:
    """Return the active coupon code from #coupon-status text, if any."""
    upper = coupon_status.upper()
    if "APPLIED" not in upper:
        return None
    for code in COUPON_RATES:
        if code in upper:
            return code
    return None


def read_cart_state(page: Page) -> dict[str, Any]:
    """Extract the current cart state as raw strings from the demo site's DOM."""
    raw = page.evaluate(
        """
        () => {
          const items = Array.from(document.querySelectorAll('.cart-item')).map(el => ({
            id: el.getAttribute('data-item-id') || '',
            price_text: el.querySelector('.cart-item-price')?.textContent?.trim() ?? null,
            qty_text: el.querySelector('.qty-value')?.textContent?.trim() ?? null,
          }));
          return {
            items,
            coupon_status: document.getElementById('coupon-status')?.textContent?.trim() ?? null,
            subtotal_text: document.getElementById('subtotal-value')?.textContent?.trim() ?? null,
            discount_text: document.getElementById('discount-value')?.textContent?.trim() ?? null,
            total_text: document.getElementById('total-value')?.textContent?.trim() ?? null,
          };
        }
        """
    )
    return raw


def verify_cart_state(
    state: dict[str, Any],
    item_removed: bool = False,
) -> VerificationResult:
    """Deterministically verify cart math using Decimal and detect stale coupon discounts."""
    if not isinstance(state, dict):
        raise ValueError("Cart state must be a dictionary")

    for required_key in ("subtotal_text", "discount_text", "total_text"):
        if required_key not in state or state[required_key] is None:
            raise ValueError(f"Missing required DOM field: {required_key}")

    items = state.get("items")
    if items is None or not isinstance(items, list):
        raise ValueError("Missing or malformed 'items' list in cart state")

    coupon_status = state.get("coupon_status")
    if coupon_status is None:
        raise ValueError("Missing required DOM field: coupon_status")

    displayed_subtotal = parse_money(state["subtotal_text"])
    displayed_discount = parse_discount_magnitude(state["discount_text"])
    displayed_total = parse_money(state["total_text"])

    expected_subtotal = Decimal("0.00")
    for item in items:
        unit_price = parse_unit_price(item)
        qty = parse_quantity(item["qty_text"] if "qty_text" in item else item.get("qty"))
        expected_subtotal += unit_price * qty
    expected_subtotal = _q(expected_subtotal)

    active_coupon = _detect_applied_coupon(coupon_status)
    discount_rate = COUPON_RATES[active_coupon] if active_coupon else Decimal("0.00")
    expected_discount = _q(expected_subtotal * discount_rate)
    expected_total = _q(expected_subtotal - expected_discount)

    # Guard against false positives on empty carts with no coupon applied
    if not items and active_coupon is None:
        return VerificationResult(
            bug_reproduced=False,
            details="Cart is empty and no coupon is applied.",
        )

    subtotal_matches = displayed_subtotal == expected_subtotal
    discount_matches = displayed_discount == expected_discount
    total_matches = displayed_total == expected_total
    total_consistent_with_displayed_discount = (
        displayed_total == _q(displayed_subtotal - displayed_discount)
    )

    is_stale_discount = (
        subtotal_matches
        and not discount_matches
        and not total_matches
        and displayed_discount > expected_discount
        and total_consistent_with_displayed_discount
    )

    if is_stale_discount and active_coupon is not None and item_removed:
        return VerificationResult(
            bug_reproduced=True,
            bug_name="stale_discount_after_item_removal",
            expected=f"${expected_total:.2f}",
            actual=f"${displayed_total:.2f}",
            details=(
                f"Stale {active_coupon} discount detected after item removal: "
                f"subtotal=${displayed_subtotal:.2f}, "
                f"expected discount=${expected_discount:.2f} -> total=${expected_total:.2f}, "
                f"displayed discount=${displayed_discount:.2f} -> total=${displayed_total:.2f}."
            ),
        )

    if is_stale_discount:
        return VerificationResult(
            bug_reproduced=False,
            expected=f"${expected_total:.2f}",
            actual=f"${displayed_total:.2f}",
            details=(
                f"Stale discount mismatch detected (expected ${expected_total:.2f}, "
                f"actual ${displayed_total:.2f}), but reproduction conditions are incomplete "
                f"(coupon={active_coupon}, item_removed={item_removed})."
            ),
        )

    if not subtotal_matches or not discount_matches or not total_matches:
        return VerificationResult(
            bug_reproduced=False,
            expected=f"${expected_total:.2f}",
            actual=f"${displayed_total:.2f}",
            details=(
                "Unrelated cart math mismatch (not consistent with stale discount): "
                f"subtotal displayed=${displayed_subtotal:.2f} expected=${expected_subtotal:.2f}; "
                f"discount displayed=${displayed_discount:.2f} expected=${expected_discount:.2f}; "
                f"total displayed=${displayed_total:.2f} expected=${expected_total:.2f}."
            ),
        )

    return VerificationResult(
        bug_reproduced=False,
        expected=f"${expected_total:.2f}",
        actual=f"${displayed_total:.2f}",
        details=f"Cart subtotal, discount, and total are correct (${displayed_total:.2f}).",
    )


def verify_page(page: Page, item_removed: bool = False) -> VerificationResult:
    """Read the live Playwright page and run deterministic cart verification."""
    return verify_cart_state(read_cart_state(page), item_removed=item_removed)
