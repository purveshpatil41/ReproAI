import logging
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from google.genai import errors
from PIL import Image

from gemma_client import GemmaClient
from schemas import BoundingBox, UIElement


def _make_503_error(retry_after: str | None = None) -> errors.ServerError:
    headers = {"Retry-After": retry_after} if retry_after else {}
    response = SimpleNamespace(status_code=503, headers=headers)
    return errors.ServerError(503, {"error": {"code": 503, "message": "Unavailable"}}, response)


def _make_429_error(retry_after: str | None = None) -> errors.ClientError:
    headers = {"Retry-After": retry_after} if retry_after else {}
    response = SimpleNamespace(status_code=429, headers=headers)
    return errors.ClientError(429, {"error": {"code": 429, "message": "Rate limited"}}, response)


def _make_400_error() -> errors.ClientError:
    response = SimpleNamespace(status_code=400, headers={})
    return errors.ClientError(400, {"error": {"code": 400, "message": "Bad request"}}, response)


def _make_ok_response(element_id: int = 1):
    fc = SimpleNamespace(name="click", args={"element_id": element_id, "reasoning": "Test click"})
    return SimpleNamespace(function_calls=[fc], text=None)


@pytest.fixture
def dummy_screenshot(tmp_path):
    img_path = tmp_path / "test.png"
    Image.new("RGB", (100, 100), color="white").save(img_path)
    return img_path


@pytest.fixture
def sample_elements():
    return [
        UIElement(
            element_id=1,
            tag="button",
            text="Add to Cart",
            selector="#add-headphones",
            bbox=BoundingBox(x=10, y=10, width=80, height=30),
        )
    ]


def test_retry_on_simulated_503_succeeds(monkeypatch, dummy_screenshot, sample_elements, caplog):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    caplog.set_level(logging.WARNING)

    client = GemmaClient(model="gemma-4-31b-it", max_retries=3, base_delay=0.01, max_delay=0.05)
    mock_generate = MagicMock(
        side_effect=[_make_503_error(), _make_503_error(), _make_ok_response(1)]
    )
    client.client = SimpleNamespace(models=SimpleNamespace(generate_content=mock_generate))

    with patch("gemma_client.time.sleep") as mock_sleep:
        action = client.decide_next_action("Cart bug", dummy_screenshot, sample_elements, [])

    assert action.action == "click"
    assert action.element_id == 1
    assert mock_generate.call_count == 3
    assert mock_sleep.call_count == 2
    assert "Transient API error on gemma-4-31b-it (attempt 1/3)" in caplog.text
    assert "Transient API error on gemma-4-31b-it (attempt 2/3)" in caplog.text


def test_respects_retry_after_on_429(monkeypatch, dummy_screenshot, sample_elements):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    client = GemmaClient(model="gemma-4-31b-it", max_retries=3, base_delay=1.0, max_delay=10.0)
    mock_generate = MagicMock(side_effect=[_make_429_error(retry_after="3"), _make_ok_response(1)])
    client.client = SimpleNamespace(models=SimpleNamespace(generate_content=mock_generate))

    with patch("gemma_client.time.sleep") as mock_sleep, patch(
        "gemma_client.random.uniform", return_value=0.1
    ):
        action = client.decide_next_action("Cart bug", dummy_screenshot, sample_elements, [])

    assert action.element_id == 1
    mock_sleep.assert_called_once_with(3.1)


def test_fallback_model_after_exhausting_retries(monkeypatch, dummy_screenshot, sample_elements, caplog):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    caplog.set_level(logging.WARNING)

    client = GemmaClient(
        model="gemma-4-26b-a4b-it",
        fallback_model="gemma-4-31b-it",
        max_retries=3,
        base_delay=0.01,
        max_delay=0.05,
    )

    def side_effect(model, contents, config):
        if model == "gemma-4-26b-a4b-it":
            raise _make_503_error()
        return _make_ok_response(1)

    mock_generate = MagicMock(side_effect=side_effect)
    client.client = SimpleNamespace(models=SimpleNamespace(generate_content=mock_generate))

    with patch("gemma_client.time.sleep"):
        action = client.decide_next_action("Cart bug", dummy_screenshot, sample_elements, [])

    assert action.action == "click"
    assert mock_generate.call_count == 5  # 4 attempts on primary (1 + 3 retries) + 1 on fallback
    assert "switching to fallback model gemma-4-31b-it" in caplog.text


def test_non_transient_400_raises_without_retry(monkeypatch, dummy_screenshot, sample_elements):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    client = GemmaClient(model="gemma-4-31b-it", max_retries=3, base_delay=0.01)
    mock_generate = MagicMock(side_effect=_make_400_error())
    client.client = SimpleNamespace(models=SimpleNamespace(generate_content=mock_generate))

    with pytest.raises(errors.ClientError):
        client.decide_next_action("Cart bug", dummy_screenshot, sample_elements, [])

    assert mock_generate.call_count == 1
