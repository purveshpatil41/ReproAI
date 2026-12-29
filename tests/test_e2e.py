from pathlib import Path
from unittest.mock import MagicMock

import pytest

from agent import ReproAgent
from schemas import AgentAction, UIElement


def _find_id(elements: list[UIElement], *, tag: str, text_contains: str = "", selector_contains: str = "") -> int:
    for elem in elements:
        if elem.tag != tag:
            continue
        if text_contains and text_contains not in elem.text:
            continue
        if selector_contains and selector_contains not in elem.selector:
            continue
        return elem.element_id
    raise AssertionError(f"Element not found: tag={tag}, text={text_contains}, selector={selector_contains}")


def test_e2e_coupon_bug_reproduction_on_demo_site(tmp_path):
    demo_uri = Path("demo_site/index.html").resolve().as_uri()

    def simulated_gemma(bug_report, screenshot_path, elements, history):
        step = len(history) + 1
        if step == 1:
            return AgentAction(
                action="click",
                element_id=_find_id(elements, tag="button", selector_contains="add-headphones"),
                reasoning="Add Wireless Headphones",
            )
        if step == 2:
            return AgentAction(
                action="click",
                element_id=_find_id(elements, tag="button", selector_contains="add-keyboard"),
                reasoning="Add Mechanical Keyboard",
            )
        if step == 3:
            return AgentAction(
                action="type",
                element_id=_find_id(elements, tag="input", selector_contains="coupon-input"),
                text="SAVE20",
                reasoning="Enter SAVE20 coupon",
            )
        if step == 4:
            return AgentAction(
                action="click",
                element_id=_find_id(elements, tag="button", selector_contains="apply-coupon-btn"),
                reasoning="Apply coupon",
            )
        return AgentAction(
            action="click",
            element_id=_find_id(elements, tag="button", selector_contains="remove-headphones"),
            reasoning="Remove headphones to check discount update",
        )

    mock_gemma = MagicMock()
    mock_gemma.decide_next_action.side_effect = simulated_gemma

    agent = ReproAgent(
        target_url=demo_uri,
        bug_report="The cart total becomes incorrect when I apply a discount coupon and remove an item.",
        max_steps=10,
        evidence_dir=tmp_path / "e2e_repro",
        gemma_client=mock_gemma,
        headless=True,
    )

    result = agent.run()

    assert result.status == "reproduced"
    assert result.bug_reproduced is True
    assert result.step_count == 5
    assert result.verification is not None
    assert result.verification.bug_name == "stale_discount_after_item_removal"
    assert result.verification.expected == "$64.00"
    assert result.verification.actual == "$44.00"
    assert Path(result.history[-1].annotated_screenshot).exists()
    assert agent.browser.page is None  # Browser cleaned up


def test_e2e_quantity_reduction_and_coupon_reapplication_no_false_positive(tmp_path):
    demo_uri = Path("demo_site/index.html").resolve().as_uri()

    def simulated_gemma(bug_report, screenshot_path, elements, history):
        step = len(history) + 1
        if step == 1:
            return AgentAction(
                action="click",
                element_id=_find_id(elements, tag="button", selector_contains="add-headphones"),
                reasoning="Add Headphones",
            )
        if step == 2:
            return AgentAction(
                action="click",
                element_id=_find_id(elements, tag="button", selector_contains="inc-headphones"),
                reasoning="Increase qty to 2",
            )
        if step == 3:
            return AgentAction(
                action="type",
                element_id=_find_id(elements, tag="input", selector_contains="coupon-input"),
                text="SAVE20",
                reasoning="Enter SAVE20",
            )
        if step == 4:
            return AgentAction(
                action="click",
                element_id=_find_id(elements, tag="button", selector_contains="apply-coupon-btn"),
                reasoning="Apply SAVE20",
            )
        if step == 5:
            # Reduce quantity 2 -> 1 (not an item removal)
            return AgentAction(
                action="click",
                element_id=_find_id(elements, tag="button", selector_contains="dec-headphones"),
                reasoning="Decrease qty from 2 to 1",
            )
        if step == 6:
            # Reapply SAVE20 coupon
            return AgentAction(
                action="click",
                element_id=_find_id(elements, tag="button", selector_contains="apply-coupon-btn"),
                reasoning="Reapply SAVE20",
            )
        return AgentAction(action="finish", reasoning="Finished without reproducing bug")

    mock_gemma = MagicMock()
    mock_gemma.decide_next_action.side_effect = simulated_gemma

    agent = ReproAgent(
        target_url=demo_uri,
        bug_report="Check quantity reduction and coupon reapplication.",
        max_steps=10,
        evidence_dir=tmp_path / "e2e_qty",
        gemma_client=mock_gemma,
        headless=True,
    )

    result = agent.run()

    assert result.status == "finished_unverified"
    assert result.bug_reproduced is False
    assert agent.item_removed_after_coupon is False
    assert agent.browser.page is None


def test_e2e_blocks_unauthorized_navigation_and_redirects_at_browser_level(tmp_path):
    demo_uri = Path("demo_site/index.html").resolve().as_uri()
    mock_gemma = MagicMock()
    agent = ReproAgent(
        target_url=demo_uri,
        bug_report="Test URL blocking.",
        evidence_dir=tmp_path / "e2e_block",
        gemma_client=mock_gemma,
        headless=True,
    )

    try:
        agent.browser.start()
        agent.browser.navigate(demo_uri)

        # Direct navigate() to external URL is blocked before reaching network
        with pytest.raises(ValueError, match="Blocked URL"):
            agent.browser.navigate("https://example.com")

        # Browser-initiated JS redirect is aborted by Playwright route handler
        agent.browser.page.evaluate("window.location.href = 'https://example.com/external'")
        agent.browser.page.wait_for_timeout(300)

        assert any("example.com" in u for u in agent.browser.blocked_requests)
        assert not agent.browser.page.url.startswith("https://example.com")
        assert agent.browser.page.url.startswith(("file://", "chrome-error://"))
    finally:
        agent.close()
        assert agent.browser.page is None


def test_e2e_preserves_evidence_and_history_on_fatal_failure(tmp_path):
    demo_uri = Path("demo_site/index.html").resolve().as_uri()

    def simulated_gemma(bug_report, screenshot_path, elements, history):
        if len(history) == 0:
            return AgentAction(
                action="click",
                element_id=_find_id(elements, tag="button", selector_contains="add-headphones"),
                reasoning="Step 1 succeeds",
            )
        raise RuntimeError("503 UNAVAILABLE after retries")

    mock_gemma = MagicMock()
    mock_gemma.decide_next_action.side_effect = simulated_gemma

    evidence_dir = tmp_path / "e2e_fail"
    agent = ReproAgent(
        target_url=demo_uri,
        bug_report="Cart bug.",
        max_steps=5,
        evidence_dir=evidence_dir,
        gemma_client=mock_gemma,
        headless=True,
    )

    result = agent.run()

    assert result.status == "fatal_error"
    assert result.bug_reproduced is False
    assert result.step_count == 1
    assert "503 UNAVAILABLE" in (result.error or "")
    assert Path(result.history[0].raw_screenshot).exists()
    assert Path(result.history[0].annotated_screenshot).exists()
    assert agent.browser.page is None
