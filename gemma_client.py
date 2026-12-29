import base64
import io
import json
from types import SimpleNamespace
from huggingface_hub import InferenceClient
from ollama import Client as OllamaClient, ResponseError
import httpx

import logging
import os
import random
import time
from pathlib import Path
from typing import Callable, Optional

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types
from PIL import Image

from schemas import AgentAction, StepRecord, UIElement

logger = logging.getLogger(__name__)

_TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504}


def _build_browser_tool() -> types.Tool:
    """Define the allowed browser actions as Gemini API function declarations."""
    return types.Tool(
        function_declarations=[
            types.FunctionDeclaration(
                name="click",
                description="Click an interactive UI element by its numbered Set-of-Mark ID.",
                parameters=types.Schema(
                    type="OBJECT",
                    properties={
                        "element_id": types.Schema(
                            type="INTEGER",
                            description="The 1-based number shown on the element's red badge.",
                        ),
                        "reasoning": types.Schema(
                            type="STRING",
                            description="Brief reason why this click helps reproduce the bug.",
                        ),
                    },
                    required=["element_id", "reasoning"],
                ),
            ),
            types.FunctionDeclaration(
                name="type",
                description="Type text into an input or textarea element by its Set-of-Mark ID.",
                parameters=types.Schema(
                    type="OBJECT",
                    properties={
                        "element_id": types.Schema(
                            type="INTEGER",
                            description="The 1-based number of the input element.",
                        ),
                        "text": types.Schema(
                            type="STRING",
                            description="The text to type into the element.",
                        ),
                        "reasoning": types.Schema(
                            type="STRING",
                            description="Brief reason why this input helps reproduce the bug.",
                        ),
                    },
                    required=["element_id", "text", "reasoning"],
                ),
            ),
            types.FunctionDeclaration(
                name="scroll",
                description="Scroll the page up or down to reveal more elements.",
                parameters=types.Schema(
                    type="OBJECT",
                    properties={
                        "direction": types.Schema(
                            type="STRING",
                            description="Scroll direction: 'up' or 'down'.",
                        ),
                        "reasoning": types.Schema(
                            type="STRING",
                            description="Brief reason for scrolling.",
                        ),
                    },
                    required=["direction", "reasoning"],
                ),
            ),
            types.FunctionDeclaration(
                name="navigate",
                description="Navigate to a specific URL.",
                parameters=types.Schema(
                    type="OBJECT",
                    properties={
                        "url": types.Schema(
                            type="STRING",
                            description="The target URL to open.",
                        ),
                        "reasoning": types.Schema(
                            type="STRING",
                            description="Brief reason for navigating.",
                        ),
                    },
                    required=["url", "reasoning"],
                ),
            ),
            types.FunctionDeclaration(
                name="finish",
                description="Stop exploration when the bug is reproduced or no further actions are needed.",
                parameters=types.Schema(
                    type="OBJECT",
                    properties={
                        "reasoning": types.Schema(
                            type="STRING",
                            description="Summary of what was observed or reproduced.",
                        ),
                    },
                    required=["reasoning"],
                ),
            ),
        ]
    )


def _is_transient_error(exc: Exception) -> bool:
    """Return True for 429 rate-limit and 5xx transient server errors."""
    if isinstance(exc, errors.ServerError):
        return True
    if isinstance(exc, errors.APIError):
        return getattr(exc, "code", None) in _TRANSIENT_STATUS_CODES
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    return status in _TRANSIENT_STATUS_CODES or isinstance(exc, (TimeoutError, httpx.TimeoutException, httpx.ConnectError))


def _get_retry_after(exc: Exception) -> Optional[float]:
    """Extract numeric Retry-After seconds from API error response headers if present."""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) if response is not None else None
    if not headers:
        return None
    raw = headers.get("Retry-After") or headers.get("retry-after")
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


class GemmaClient:
    """Multimodal Gemma 4 client with retry/backoff and optional fallback model."""

    def __init__(
        self,
        model: Optional[str] = None,
        fallback_model: Optional[str] = None,
        max_retries: int = 1,
        base_delay: float = 1.0,
        max_delay: float = 16.0,
        request_timeout_seconds: float = 30.0,
        event_callback: Optional[Callable[[str], None]] = None,
        provider: Optional[str] = None,
    ):
        load_dotenv()
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        self.provider = (provider or os.getenv("LLM_PROVIDER", "gemini")).strip().lower()
        if self.provider not in {"gemini", "huggingface", "ollama"}:
            raise ValueError("LLM_PROVIDER must be gemini, huggingface or ollama")
        self.hf_token = os.getenv("HF_TOKEN", "").strip()
        self.hf_model = os.getenv("HF_MODEL", "google/gemma-4-26B-A4B-it").strip()
        self.hf_provider = os.getenv("HF_PROVIDER", "auto").strip()
        if self.provider == "gemini" and not api_key:
            raise ValueError("GEMINI_API_KEY is missing in .env")
        if self.provider == "huggingface" and not self.hf_token:
            raise ValueError("HF_TOKEN is missing in .env")
        self.ollama_model = os.getenv("OLLAMA_MODEL", "gemma4:e2b").strip()
        self.ollama_host = os.getenv("OLLAMA_HOST", "http://localhost:11434").strip()
        self.ollama_num_ctx = int(os.getenv("OLLAMA_NUM_CTX", "4096"))
        if self.ollama_num_ctx < 1:
            raise ValueError("OLLAMA_NUM_CTX must be positive")
        thinking = os.getenv("OLLAMA_THINK", "false").strip().lower()
        if thinking not in {"true", "false", "auto"}:
            raise ValueError("OLLAMA_THINK must be true, false or auto")
        self.ollama_think = None if thinking == "auto" else thinking == "true"
        if self.ollama_model.split(":")[0] != "gemma4":
            raise ValueError("OLLAMA_MODEL must use Gemma 4")
        self.deadline = None
        self._active_route = None

        self.model = model or os.getenv("GEMMA_MODEL", "gemma-4-31b-it").strip()
        env_fallback = os.getenv("GEMMA_FALLBACK_MODEL", "gemma-4-26b-a4b-it").strip()
        self.fallback_model = (
            fallback_model.strip() if fallback_model is not None else env_fallback
        ) or None
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.request_timeout_seconds = request_timeout_seconds
        self.event_callback = event_callback
        self.client = genai.Client(api_key=api_key) if api_key else None
        self._tool = _build_browser_tool()
        for name in (self.model, self.fallback_model, self.hf_model):
            if name and not name.lower().split("/")[-1].startswith("gemma-4-"):
                raise ValueError("Runtime models must be Gemma 4 models")

    def set_deadline(self, deadline: float) -> None:
        """Receive the agent's absolute monotonic deadline."""
        self.deadline = deadline

    def _remaining(self) -> float:
        remaining = float("inf") if self.deadline is None else self.deadline - time.perf_counter()
        if remaining <= 0.01:
            raise TimeoutError("Execution deadline exceeded before model request")
        return remaining

    def _safe_error(self, exc: Exception) -> str:
        message = str(exc)
        for secret in (self.hf_token, os.getenv("GEMINI_API_KEY", "")):
            if secret:
                message = message.replace(secret, "[REDACTED]")
        return message

    def _browser_tools(self) -> list[dict]:
        """Reuse browser declarations for SDKs that accept JSON Schema tools."""
        def schema(value):
            if isinstance(value, dict):
                return {key: (item.lower() if key == "type" and isinstance(item, str)
                              else schema(item)) for key, item in value.items()}
            if isinstance(value, list):
                return [schema(item) for item in value]
            return value
        return [{"type": "function", "function": {
            "name": declaration.name, "description": declaration.description,
            "parameters": schema(declaration.parameters.model_dump(mode="json", exclude_none=True)),
        }} for declaration in self._tool.function_declarations]

    def _generate_ollama(self, model_name, contents, timeout):
        image, prompt = contents
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        kwargs = dict(
            model=model_name,
            messages=[{"role": "user", "content": prompt, "images": [buffer.getvalue()]}],
            tools=self._browser_tools(), stream=False,
            options={"num_ctx": self.ollama_num_ctx, "temperature": 0.1},
        )
        if self.ollama_think is not None:
            kwargs["think"] = self.ollama_think
        started = time.perf_counter()
        try:
            response = OllamaClient(host=self.ollama_host, timeout=timeout).chat(**kwargs)
        except ResponseError as exc:
            # Older servers/models may reject thinking control. Retry only that case.
            message = str(exc).lower()
            unsupported = ("not support" in message or "unsupported" in message)
            if exc.status_code != 400 or "think" not in message or not unsupported or "think" not in kwargs:
                raise
            self._emit("Ollama does not support thinking control; omitting think")
            kwargs.pop("think")
            remaining = min(timeout - (time.perf_counter() - started), self._remaining())
            if remaining <= 0.01:
                raise TimeoutError("Execution deadline exceeded before Ollama compatibility retry") from None
            response = OllamaClient(host=self.ollama_host, timeout=remaining).chat(**kwargs)
        return SimpleNamespace(function_calls=[SimpleNamespace(
            name=call.function.name, args=dict(call.function.arguments or {})
        ) for call in (response.message.tool_calls or [])], text=None)

    def _generate_huggingface(self, model_name, contents, timeout):
        image, prompt = contents
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        image_url = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
        tools = self._browser_tools()
        response = InferenceClient(provider=self.hf_provider, api_key=self.hf_token,
                                   timeout=timeout).chat_completion(
            model=model_name, messages=[{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": image_url}},
            ]}], tools=tools, temperature=0.1, max_tokens=512)
        calls = response.choices[0].message.tool_calls or []
        return SimpleNamespace(function_calls=[SimpleNamespace(
            name=call.function.name,
            args=json.loads(call.function.arguments) if isinstance(call.function.arguments, str)
            else call.function.arguments) for call in calls], text=None)

    def _emit(self, message: str) -> None:
        if self.event_callback is not None:
            self.event_callback(message)

    def _compute_delay(self, attempt: int, retry_after: Optional[float]) -> float:
        """Compute exponential backoff with jitter, respecting Retry-After when provided."""
        if retry_after is not None:
            return min(max(retry_after, 0.0), self.max_delay) + random.uniform(0.0, 0.25)
        exp_delay = min(self.base_delay * (2 ** attempt), self.max_delay)
        return exp_delay + random.uniform(0.0, 0.5 * exp_delay)

    def _generate_with_retries(
        self,
        model_name: str,
        contents: list,
        config: types.GenerateContentConfig,
        role_label: str = "primary",
    ):
        """Call generate_content on a single model with up to max_retries on transient errors."""
        last_error: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                self._emit(f"Waiting for {role_label} model ({model_name}) response...")
                timeout = min(self.request_timeout_seconds, self._remaining())
                if role_label == "ollama":
                    return self._generate_ollama(model_name, contents, timeout)
                if role_label == "huggingface":
                    return self._generate_huggingface(model_name, contents, timeout)
                config.http_options = types.HttpOptions(timeout=max(1, int(timeout * 1000)))
                return self.client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=config,
                )
            except Exception as exc:
                if not _is_transient_error(exc):
                    logger.error("Non-transient API error on %s: %s", model_name, self._safe_error(exc))
                    self._emit(f"Gemma API non-transient error on {model_name}: {self._safe_error(exc)}")
                    raise

                code = getattr(exc, "code", None) or "transient error"
                self._emit(f"Gemma API returned {code} on {model_name}")
                last_error = exc
                if attempt >= self.max_retries:
                    logger.error(
                        "Exhausted %d retries on model %s. Last error: %s",
                        self.max_retries,
                        model_name,
                        self._safe_error(exc),
                    )
                    self._emit(f"Exhausted {self.max_retries} retries on {role_label} model ({model_name})")
                    break

                delay = self._compute_delay(attempt, _get_retry_after(exc))
                logger.warning(
                    "Transient API error on %s (attempt %d/%d): %s. Retrying in %.2fs...",
                    model_name,
                    attempt + 1,
                    self.max_retries,
                    self._safe_error(exc),
                    delay,
                )
                self._emit(
                    f"Retrying {role_label} model ({attempt + 1}/{self.max_retries}) in {delay:.1f}s..."
                )
                remaining = self._remaining()
                if delay + 0.01 >= remaining:
                    raise TimeoutError("Execution deadline exceeded during retry backoff") from None
                time.sleep(delay)

        assert last_error is not None
        raise last_error

    def decide_next_action(
        self,
        bug_report: str,
        screenshot_path: str | Path,
        elements: list[UIElement],
        history: list[StepRecord],
    ) -> AgentAction:
        """Send annotated screenshot, bug report, and history to Gemma 4 and return an AgentAction."""
        elements_text = "\n".join(
            f"[{e.element_id}] <{e.tag}> {e.text!r}" for e in elements
        ) or "No interactive elements detected."

        history_text = "\n".join(
            f"Step {s.step}: {s.action.action}("
            f"element_id={s.action.element_id}, text={s.action.text!r}, "
            f"direction={s.action.direction!r}) -> {s.verification.details}"
            for s in history
        ) or "None yet."

        prompt = (
            "You are ReproAI, an autonomous QA bug-reproduction agent.\n"
            "Look at the Set-of-Mark annotated screenshot where interactive elements have red numbered badges.\n"
            "Select the single best next browser action by calling one of the provided tools.\n\n"
            f"Bug Report:\n{bug_report}\n\n"
            f"Detected Interactive Elements:\n{elements_text}\n\n"
            f"Action History:\n{history_text}\n"
        )

        with Image.open(screenshot_path) as img:
            image_copy = img.copy()

        contents = [image_copy, prompt]
        config = types.GenerateContentConfig(
            tools=[self._tool],
            temperature=0.1,
            http_options=types.HttpOptions(
                timeout=int(self.request_timeout_seconds * 1000)
            ),
        )

        routes = [("ollama", self.ollama_model)] if self.provider == "ollama" else ([("huggingface", self.hf_model)] if self.provider == "huggingface" else [
            ("primary", self.model), ("fallback", self.fallback_model),
            ("huggingface", self.hf_model if self.hf_token else None),
        ])
        routes = list(dict.fromkeys(route for route in routes if route[1]))
        if self._active_route in routes:
            routes = routes[routes.index(self._active_route):]
        for index, (role, model_name) in enumerate(routes):
            self._remaining()
            try:
                response = self._generate_with_retries(model_name, contents, config, role)
                if not response.function_calls or len(response.function_calls) != 1:
                    raise ValueError("Gemma must return exactly one native function call")
                fc = response.function_calls[0]
                action = AgentAction(action=fc.name, **dict(fc.args or {}))
                self._remaining()
                self._active_route = (role, model_name)
                self._emit(f"Validated action from {role} model ({model_name})")
                return action
            except Exception as exc:
                if not _is_transient_error(exc) or index == len(routes) - 1:
                    # Do not leak provider credentials through UI exception messages.
                    if self._safe_error(exc) != str(exc):
                        raise RuntimeError(self._safe_error(exc)) from None
                    raise
                next_role, next_model = routes[index + 1]
                logger.warning("switching to fallback model %s (%s)", next_model, next_role)
                self._emit(f"Switching to {next_role} model ({next_model})")
        raise RuntimeError("No Gemma provider configured")
