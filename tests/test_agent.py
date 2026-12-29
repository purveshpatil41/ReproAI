from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from agent import ReproAgent, validate_allowed_url
from schemas import AgentAction, BoundingBox, UIElement, VerificationResult
import verifier


def _make_elements() -> list[UIElement]:
    return [
        UIElement(
            element_id=1,
            tag="button",
            text="Remove",
            selector="#remove-headphones",
            bbox=BoundingBox(x=10, y=10, width=60, height=25),
        )
    ]


def _make_mock_browser(demo_uri: str, elements: list[UIElement]):
    browser = MagicMock()
    browser.page = SimpleNamespace(url=demo_uri)
    browser.capture_and_annotate.return_value = elements
    browser.execute_action.return_value = "Clicked element [1]"
    return browser


def test_validate_allowed_url_accepts_approved_targets():
    demo_uri = Path("demo_site/index.html").resolve().as_uri()
    assert validate_allowed_url(demo_uri) == demo_uri
    assert validate_allowed_url("http://localhost:8000") == "http://localhost:8000"
    assert validate_allowed_url("http://127.0.0.1:8000/index.html") == "http://127.0.0.1:8000/index.html"


def test_validate_allowed_url_blocks_external_and_unsafe_targets():
    with pytest.raises(ValueError, match="Blocked URL"):
        validate_allowed_url("https://example.com")

    with pytest.raises(ValueError, match="Blocked file URL"):
        validate_allowed_url(Path("README.md").resolve().as_uri())

    with pytest.raises(ValueError, match="Blocked URL scheme"):
        validate_allowed_url("javascript:alert(1)")


def test_agent_initialization_with_injected_dependencies(tmp_path):
    demo_uri = Path("demo_site/index.html").resolve().as_uri()
    mock_browser = MagicMock()
    mock_gemma = MagicMock()
    mock_verifier = MagicMock(return_value=VerificationResult(bug_reproduced=False))

    agent = ReproAgent(
        target_url=demo_uri,
        bug_report="Cart total is wrong after coupon and item removal.",
        evidence_dir=tmp_path / "evidence",
        browser_controller=mock_browser,
        gemma_client=mock_gemma,
        verifier_fn=mock_verifier,
    )

    assert agent.target_url == demo_uri
    assert agent.max_steps == 15
    assert agent.history == []
    assert agent.evidence_dir.exists()
    assert agent.previous_cart_state is None
    assert agent.current_cart_state is None
    assert agent.coupon_applied_seen is False
    assert agent.item_removed_after_coupon is False
    assert agent.last_verification is None

    agent.close()
    mock_browser.close.assert_called_once()


def test_step_detects_stale_discount_after_item_removal(tmp_path):
    demo_uri = Path("demo_site/index.html").resolve().as_uri()
    mock_browser = _make_mock_browser(demo_uri, _make_elements())
    mock_gemma = MagicMock()
    mock_gemma.decide_next_action.return_value = AgentAction(
        action="click", element_id=1, reasoning="Remove headphones after coupon"
    )

    before_state = {
        "items": [
            {"id": "headphones", "price_text": "$100.00 x 1 = $100.00", "qty_text": "1"},
            {"id": "keyboard", "price_text": "$80.00 x 1 = $80.00", "qty_text": "1"},
        ],
        "coupon_status": "Coupon SAVE20 applied (20% off).",
        "subtotal_text": "$180.00",
        "discount_text": "-$36.00",
        "total_text": "$144.00",
    }
    after_state = {
        "items": [
            {"id": "keyboard", "price_text": "$80.00 x 1 = $80.00", "qty_text": "1"},
        ],
        "coupon_status": "Coupon SAVE20 applied (20% off).",
        "subtotal_text": "$80.00",
        "discount_text": "-$36.00",
        "total_text": "$44.00",
    }
    cart_reader = MagicMock(side_effect=[before_state, after_state])

    agent = ReproAgent(
        target_url=demo_uri,
        bug_report="Cart total wrong after coupon and remove.",
        evidence_dir=tmp_path / "evidence",
        browser_controller=mock_browser,
        gemma_client=mock_gemma,
        verifier_fn=lambda page, item_removed=False: verifier.verify_cart_state(
            after_state, item_removed=item_removed
        ),
        cart_reader_fn=cart_reader,
    )

    record = agent.step()

    assert len(agent.history) == 1
    assert agent.coupon_applied_seen is True
    assert agent.item_removed_after_coupon is True
    assert agent.previous_discount == Decimal("36.00")
    assert record.verification.bug_reproduced is True
    assert record.verification.bug_name == "stale_discount_after_item_removal"
    mock_browser.execute_action.assert_called_once()


def test_step_resets_tracking_when_coupon_cleared_and_finish_is_not_bug(tmp_path):
    demo_uri = Path("demo_site/index.html").resolve().as_uri()
    mock_browser = _make_mock_browser(demo_uri, _make_elements())
    mock_gemma = MagicMock()
    mock_gemma.decide_next_action.return_value = AgentAction(
        action="finish", reasoning="Stopping exploration"
    )

    before_state = {
        "items": [{"id": "keyboard", "price_text": "$80.00 x 1 = $80.00", "qty_text": "1"}],
        "coupon_status": "Coupon SAVE20 applied (20% off).",
        "subtotal_text": "$80.00",
        "discount_text": "-$36.00",
        "total_text": "$44.00",
    }
    after_state = {
        "items": [{"id": "keyboard", "price_text": "$80.00 x 1 = $80.00", "qty_text": "1"}],
        "coupon_status": "Invalid coupon code.",
        "subtotal_text": "$80.00",
        "discount_text": "-$0.00",
        "total_text": "$80.00",
    }

    agent = ReproAgent(
        target_url=demo_uri,
        bug_report="Cart total wrong.",
        evidence_dir=tmp_path / "evidence",
        browser_controller=mock_browser,
        gemma_client=mock_gemma,
        verifier_fn=lambda page, item_removed=False: verifier.verify_cart_state(
            after_state, item_removed=item_removed
        ),
        cart_reader_fn=MagicMock(side_effect=[before_state, after_state]),
    )
    agent.item_removed_after_coupon = True

    record = agent.step()

    assert record.action.action == "finish"
    assert record.verification.bug_reproduced is False
    assert agent.item_removed_after_coupon is False
    assert agent.coupon_applied_seen is False
    mock_browser.execute_action.assert_not_called()


def test_step_handles_invalid_element_id_and_api_failure_safely(tmp_path):
    demo_uri = Path("demo_site/index.html").resolve().as_uri()
    mock_browser = _make_mock_browser(demo_uri, _make_elements())
    mock_gemma = MagicMock()
    # Invalid element_id=99 (only 1 exists)
    mock_gemma.decide_next_action.return_value = AgentAction(
        action="click", element_id=99, reasoning="Bad ID"
    )
    state = {
        "items": [],
        "coupon_status": "",
        "subtotal_text": "$0.00",
        "discount_text": "-$0.00",
        "total_text": "$0.00",
    }

    agent = ReproAgent(
        target_url=demo_uri,
        bug_report="Cart total wrong.",
        evidence_dir=tmp_path / "evidence",
        browser_controller=mock_browser,
        gemma_client=mock_gemma,
        cart_reader_fn=MagicMock(return_value=state),
    )

    rec1 = agent.step()
    assert rec1.verification.bug_reproduced is False
    assert "unknown element_id=99" in rec1.verification.details
    assert rec1.error is not None
    mock_browser.execute_action.assert_not_called()

    # Simulated API failure raises RuntimeError (handled as fatal_error in run())
    mock_gemma.decide_next_action.side_effect = RuntimeError("503 UNAVAILABLE")
    with pytest.raises(RuntimeError, match="503 UNAVAILABLE"):
        agent.step()


def test_run_stops_when_bug_reproduced_and_recovers_from_invalid_action(tmp_path):
    demo_uri = Path("demo_site/index.html").resolve().as_uri()
    mock_browser = _make_mock_browser(demo_uri, _make_elements())
    mock_gemma = MagicMock()
    # Step 1: invalid element_id=99 (recoverable) -> Step 2: valid click(1) reproduces bug
    mock_gemma.decide_next_action.side_effect = [
        AgentAction(action="click", element_id=99, reasoning="Bad ID"),
        AgentAction(action="click", element_id=1, reasoning="Remove headphones"),
    ]

    before_state = {
        "items": [
            {"id": "headphones", "price_text": "$100.00 x 1 = $100.00", "qty_text": "1"},
            {"id": "keyboard", "price_text": "$80.00 x 1 = $80.00", "qty_text": "1"},
        ],
        "coupon_status": "Coupon SAVE20 applied (20% off).",
        "subtotal_text": "$180.00",
        "discount_text": "-$36.00",
        "total_text": "$144.00",
    }
    after_state = {
        "items": [{"id": "keyboard", "price_text": "$80.00 x 1 = $80.00", "qty_text": "1"}],
        "coupon_status": "Coupon SAVE20 applied (20% off).",
        "subtotal_text": "$80.00",
        "discount_text": "-$36.00",
        "total_text": "$44.00",
    }

    agent = ReproAgent(
        target_url=demo_uri,
        bug_report="Cart total wrong after coupon and remove.",
        max_steps=5,
        evidence_dir=tmp_path / "evidence",
        browser_controller=mock_browser,
        gemma_client=mock_gemma,
        verifier_fn=lambda page, item_removed=False: verifier.verify_cart_state(
            after_state, item_removed=item_removed
        ),
        cart_reader_fn=MagicMock(side_effect=[before_state, before_state, after_state]),
    )

    result = agent.run()

    assert result.status == "reproduced"
    assert result.bug_reproduced is True
    assert result.step_count == 2
    assert result.verification is not None
    assert result.verification.bug_name == "stale_discount_after_item_removal"
    assert result.duration_seconds >= 0.0
    assert result.evidence_dir == str(tmp_path / "evidence")
    # Second Gemma call received Step 1's error in history
    second_call_history = mock_gemma.decide_next_action.call_args_list[1].kwargs["history"]
    assert len(second_call_history) == 1
    assert "unknown element_id=99" in second_call_history[0].verification.details
    mock_browser.close.assert_called_once()


def test_run_stops_on_unverified_finish(tmp_path):
    demo_uri = Path("demo_site/index.html").resolve().as_uri()
    mock_browser = _make_mock_browser(demo_uri, _make_elements())
    mock_gemma = MagicMock()
    mock_gemma.decide_next_action.return_value = AgentAction(
        action="finish", reasoning="Done exploring"
    )
    state = {
        "items": [],
        "coupon_status": "",
        "subtotal_text": "$0.00",
        "discount_text": "-$0.00",
        "total_text": "$0.00",
    }

    agent = ReproAgent(
        target_url=demo_uri,
        bug_report="Cart total wrong.",
        max_steps=5,
        evidence_dir=tmp_path / "evidence",
        browser_controller=mock_browser,
        gemma_client=mock_gemma,
        verifier_fn=lambda page, item_removed=False: verifier.verify_cart_state(
            state, item_removed=item_removed
        ),
        cart_reader_fn=MagicMock(return_value=state),
    )

    result = agent.run()

    assert result.status == "finished_unverified"
    assert result.bug_reproduced is False
    assert result.step_count == 1
    mock_browser.close.assert_called_once()


def test_run_stops_at_max_steps_limit(tmp_path):
    demo_uri = Path("demo_site/index.html").resolve().as_uri()
    mock_browser = _make_mock_browser(demo_uri, _make_elements())
    mock_gemma = MagicMock()
    mock_gemma.decide_next_action.return_value = AgentAction(
        action="click", element_id=1, reasoning="Keep clicking"
    )
    state = {
        "items": [],
        "coupon_status": "",
        "subtotal_text": "$0.00",
        "discount_text": "-$0.00",
        "total_text": "$0.00",
    }

    agent = ReproAgent(
        target_url=demo_uri,
        bug_report="Cart total wrong.",
        max_steps=3,
        evidence_dir=tmp_path / "evidence",
        browser_controller=mock_browser,
        gemma_client=mock_gemma,
        verifier_fn=lambda page, item_removed=False: verifier.verify_cart_state(
            state, item_removed=item_removed
        ),
        cart_reader_fn=MagicMock(return_value=state),
    )

    result = agent.run()

    assert result.status == "max_steps_reached"
    assert result.bug_reproduced is False
    assert result.step_count == 3
    mock_browser.close.assert_called_once()


def test_run_handles_fatal_error_preserves_history_and_cleans_up_browser(tmp_path):
    demo_uri = Path("demo_site/index.html").resolve().as_uri()
    mock_browser = _make_mock_browser(demo_uri, _make_elements())
    mock_gemma = MagicMock()
    mock_gemma.decide_next_action.side_effect = [
        AgentAction(action="click", element_id=1, reasoning="Step 1 OK"),
        RuntimeError("503 UNAVAILABLE after retries"),
    ]
    state = {
        "items": [],
        "coupon_status": "",
        "subtotal_text": "$0.00",
        "discount_text": "-$0.00",
        "total_text": "$0.00",
    }

    agent = ReproAgent(
        target_url=demo_uri,
        bug_report="Cart total wrong.",
        max_steps=5,
        evidence_dir=tmp_path / "evidence",
        browser_controller=mock_browser,
        gemma_client=mock_gemma,
        verifier_fn=lambda page, item_removed=False: verifier.verify_cart_state(
            state, item_removed=item_removed
        ),
        cart_reader_fn=MagicMock(return_value=state),
    )

    result = agent.run()

    assert result.status == "fatal_error"
    assert result.bug_reproduced is False
    assert result.step_count == 1  # Step 1 history preserved before Step 2 fatal API error
    assert "503 UNAVAILABLE" in (result.error or "")
    mock_browser.close.assert_called_once()


def test_run_emits_live_callbacks_and_enforces_deadline(tmp_path):
    demo_uri = Path("demo_site/index.html").resolve().as_uri()
    mock_browser = _make_mock_browser(demo_uri, _make_elements())
    mock_gemma = MagicMock()
    mock_gemma.event_callback = None
    mock_gemma.decide_next_action.return_value = AgentAction(
        action="click", element_id=1, reasoning="Click"
    )
    state = {
        "items": [],
        "coupon_status": "",
        "subtotal_text": "$0.00",
        "discount_text": "-$0.00",
        "total_text": "$0.00",
    }

    events: list[tuple[str, dict]] = []
    agent = ReproAgent(
        target_url=demo_uri,
        bug_report="Cart bug.",
        max_steps=5,
        max_duration_seconds=5.0,
        evidence_dir=tmp_path / "evidence",
        browser_controller=mock_browser,
        gemma_client=mock_gemma,
        verifier_fn=lambda page, item_removed=False: verifier.verify_cart_state(
            state, item_removed=item_removed
        ),
        cart_reader_fn=MagicMock(return_value=state),
        event_callback=lambda msg, payload: events.append((msg, payload)),
    )

    result = agent.run()
    assert result.status == "max_steps_reached"
    messages = [m for m, _ in events]
    assert "Browser initialized" in messages
    assert "Screenshot captured" in messages
    assert any(m.startswith("Gemma selected click") for m in messages)
    assert "Browser action executed" in messages
    assert "Cart verification completed" in messages

    # Now verify bounded execution deadline terminates the run
    events_deadline: list[str] = []
    agent_deadline = ReproAgent(
        target_url=demo_uri,
        bug_report="Cart bug.",
        max_steps=5,
        max_duration_seconds=0.0001,
        evidence_dir=tmp_path / "evidence_dl",
        browser_controller=mock_browser,
        gemma_client=mock_gemma,
        verifier_fn=lambda page, item_removed=False: verifier.verify_cart_state(
            state, item_removed=item_removed
        ),
        cart_reader_fn=MagicMock(return_value=state),
        event_callback=lambda msg, payload: events_deadline.append(msg),
    )
    dl_result = agent_deadline.run()
    assert dl_result.status == "fatal_error"
    assert "Execution deadline exceeded" in (dl_result.error or "")
