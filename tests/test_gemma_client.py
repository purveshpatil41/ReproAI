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


@pytest.fixture(autouse=True)
def gemini_default(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")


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


def test_hf_image_tools_and_sticky_routing(monkeypatch, dummy_screenshot, sample_elements):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("HF_TOKEN", "hf_test")
    client = GemmaClient(provider="gemini", max_retries=0)
    generate = MagicMock(side_effect=_make_503_error())
    client.client = SimpleNamespace(models=SimpleNamespace(generate_content=generate))
    hf_response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(tool_calls=[
        SimpleNamespace(function=SimpleNamespace(name="click", arguments='{"element_id":1,"reasoning":"test"}'))
    ]))])
    with patch("gemma_client.InferenceClient") as hf:
        hf.return_value.chat_completion.return_value = hf_response
        for _ in range(2):
            assert client.decide_next_action("bug", dummy_screenshot, sample_elements, []).element_id == 1
        assert generate.call_count == 2
        assert hf.return_value.chat_completion.call_count == 2
        payload = hf.return_value.chat_completion.call_args.kwargs
        assert payload["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
        assert len(payload["tools"]) == 5
        assert payload["tools"][0]["function"]["parameters"]["type"] == "object"


def test_direct_hf_and_deadline(monkeypatch, dummy_screenshot, sample_elements):
    import time
    monkeypatch.setenv("HF_TOKEN", "hf_test")
    client = GemmaClient(provider="huggingface")
    client.set_deadline(time.perf_counter() - 1)
    with patch("gemma_client.InferenceClient") as hf:
        with pytest.raises(TimeoutError):
            client.decide_next_action("bug", dummy_screenshot, sample_elements, [])
        hf.assert_not_called()


def test_deadline_caps_request_timeout(monkeypatch, dummy_screenshot, sample_elements):
    import time
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    client = GemmaClient(provider="gemini", request_timeout_seconds=30)
    client.set_deadline(time.perf_counter() + 2)
    generate = MagicMock(return_value=_make_ok_response())
    client.client = SimpleNamespace(models=SimpleNamespace(generate_content=generate))
    client.decide_next_action("bug", dummy_screenshot, sample_elements, [])
    assert 0 < generate.call_args.kwargs["config"].http_options.timeout <= 2000


def test_hf_transient_retry(monkeypatch, dummy_screenshot, sample_elements):
    monkeypatch.setenv("HF_TOKEN", "hf_test")
    client = GemmaClient(provider="huggingface", max_retries=1)
    error = RuntimeError("unavailable")
    error.response = SimpleNamespace(status_code=503, headers={})
    with patch.object(client, "_generate_huggingface", side_effect=[error, _make_ok_response()]) as generate, patch("gemma_client.time.sleep"):
        assert client.decide_next_action("bug", dummy_screenshot, sample_elements, []).action == "click"
        assert generate.call_count == 2


def test_deadline_prevents_long_backoff(monkeypatch, dummy_screenshot, sample_elements):
    import time
    monkeypatch.setenv("HF_TOKEN", "hf_test")
    client = GemmaClient(provider="huggingface", base_delay=10)
    client.set_deadline(time.perf_counter() + 1)
    with patch.object(client, "_generate_huggingface", side_effect=_make_503_error()), patch("gemma_client.time.sleep") as sleep:
        with pytest.raises(TimeoutError):
            client.decide_next_action("bug", dummy_screenshot, sample_elements, [])
        sleep.assert_not_called()


def test_hf_invalid_action_never_becomes_sticky(monkeypatch, dummy_screenshot, sample_elements):
    monkeypatch.setenv("HF_TOKEN", "hf_test")
    client = GemmaClient(provider="huggingface")
    response = SimpleNamespace(function_calls=[SimpleNamespace(name="type", args={"element_id": 1})])
    with patch.object(client, "_generate_huggingface", return_value=response):
        with pytest.raises(ValueError):
            client.decide_next_action("bug", dummy_screenshot, sample_elements, [])
    assert client._active_route is None


@pytest.fixture
def ollama_response():
    return SimpleNamespace(message=SimpleNamespace(tool_calls=[SimpleNamespace(
        function=SimpleNamespace(name="click", arguments={"element_id": 1, "reasoning": "test"})
    )]))


def test_ollama_payload_and_direct_sticky_route(monkeypatch, dummy_screenshot, sample_elements, ollama_response):
    from schemas import StepRecord, AgentAction, VerificationResult
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_NUM_CTX", "4096")
    monkeypatch.setenv("OLLAMA_THINK", "false")
    client = GemmaClient()
    history = [StepRecord(step=1, action=AgentAction(action="finish", reasoning="prior"),
        raw_screenshot="raw.png", annotated_screenshot="ann.png",
        verification=VerificationResult(bug_reproduced=False, details="prior observation"))]
    with patch("gemma_client.OllamaClient") as sdk, patch.object(client, "_generate_huggingface") as hf:
        sdk.return_value.chat.return_value = ollama_response
        for _ in range(2):
            assert client.decide_next_action("Cart bug", dummy_screenshot, sample_elements, history).element_id == 1
        kwargs = sdk.return_value.chat.call_args.kwargs
        assert kwargs["model"] == "gemma4:e2b"
        assert kwargs["think"] is False
        assert kwargs["options"]["num_ctx"] == 4096
        message = kwargs["messages"][0]
        assert message["images"][0].startswith(b"\x89PNG")
        assert all(text in message["content"] for text in ("Cart bug", "Add to Cart", "Step 1", "prior observation"))
        assert len(kwargs["tools"]) == 5
        assert kwargs["tools"][0]["function"]["parameters"]["type"] == "object"
        assert client._active_route == ("ollama", "gemma4:e2b")
        hf.assert_not_called()


def test_ollama_think_compatibility(monkeypatch, dummy_screenshot, sample_elements, ollama_response):
    from ollama import ResponseError
    monkeypatch.setenv("OLLAMA_THINK", "false")
    client = GemmaClient(provider="ollama")
    with patch("gemma_client.OllamaClient") as sdk:
        sdk.return_value.chat.side_effect = [ResponseError("does not support thinking", 400), ollama_response]
        client.decide_next_action("bug", dummy_screenshot, sample_elements, [])
        assert sdk.return_value.chat.call_count == 2
        assert "think" not in sdk.return_value.chat.call_args.kwargs


@pytest.mark.parametrize("calls", [[], [SimpleNamespace(function=SimpleNamespace(name="type", arguments={"element_id": 1}))]])
def test_ollama_invalid_calls(calls, dummy_screenshot, sample_elements):
    client = GemmaClient(provider="ollama")
    with patch("gemma_client.OllamaClient") as sdk:
        sdk.return_value.chat.return_value = SimpleNamespace(message=SimpleNamespace(tool_calls=calls))
        with pytest.raises(ValueError):
            client.decide_next_action("bug", dummy_screenshot, sample_elements, [])
        assert client._active_route is None


def test_ollama_timeout_retry_and_deadline(dummy_screenshot, sample_elements, ollama_response):
    import time
    import httpx
    client = GemmaClient(provider="ollama", max_retries=1, base_delay=0)
    client.set_deadline(time.perf_counter() + 2)
    with patch("gemma_client.OllamaClient") as sdk:
        sdk.return_value.chat.side_effect = [httpx.ReadTimeout("timeout"), ollama_response]
        client.decide_next_action("bug", dummy_screenshot, sample_elements, [])
        assert sdk.return_value.chat.call_count == 2
        assert 0 < sdk.call_args.kwargs["timeout"] <= 2
    client.set_deadline(time.perf_counter() - 1)
    with patch("gemma_client.OllamaClient") as sdk:
        with pytest.raises(TimeoutError):
            client.decide_next_action("bug", dummy_screenshot, sample_elements, [])
        sdk.assert_not_called()


def test_ollama_missing_model_not_retried(dummy_screenshot, sample_elements):
    from ollama import ResponseError
    client = GemmaClient(provider="ollama")
    with patch("gemma_client.OllamaClient") as sdk:
        sdk.return_value.chat.side_effect = ResponseError("model not found", 404)
        with pytest.raises(ResponseError):
            client.decide_next_action("bug", dummy_screenshot, sample_elements, [])
        assert sdk.return_value.chat.call_count == 1


def test_ollama_config(monkeypatch, dummy_screenshot, sample_elements, ollama_response):
    monkeypatch.setenv("OLLAMA_MODEL", "gemma4:e2b")
    monkeypatch.setenv("OLLAMA_NUM_CTX", "8192")
    monkeypatch.setenv("OLLAMA_THINK", "auto")
    client = GemmaClient(provider="ollama")
    with patch("gemma_client.OllamaClient") as sdk:
        sdk.return_value.chat.return_value = ollama_response
        client.decide_next_action("bug", dummy_screenshot, sample_elements, [])
        assert "think" not in sdk.return_value.chat.call_args.kwargs
        assert sdk.return_value.chat.call_args.kwargs["options"]["num_ctx"] == 8192
    monkeypatch.setenv("OLLAMA_MODEL", "other-model")
    with pytest.raises(ValueError, match="Gemma 4"):
        GemmaClient(provider="ollama")
