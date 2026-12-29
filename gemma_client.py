import logging
import os
import random
import time
from pathlib import Path
from typing import Optional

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
    return False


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
        max_retries: int = 3,
        base_delay: float = 1.0,
        max_delay: float = 16.0,
    ):
        load_dotenv()
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise ValueError("GEMINI_API_KEY is missing in .env")

        self.model = model or os.getenv("GEMMA_MODEL", "gemma-4-31b-it").strip()
        env_fallback = os.getenv("GEMMA_FALLBACK_MODEL", "").strip()
        self.fallback_model = (
            fallback_model.strip() if fallback_model is not None else env_fallback
        ) or None
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.client = genai.Client(api_key=api_key)
        self._tool = _build_browser_tool()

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
    ):
        """Call generate_content on a single model with up to max_retries on transient errors."""
        last_error: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                return self.client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=config,
                )
            except Exception as exc:
                if not _is_transient_error(exc):
                    logger.error("Non-transient API error on %s: %s", model_name, exc)
                    raise

                last_error = exc
                if attempt >= self.max_retries:
                    logger.error(
                        "Exhausted %d retries on model %s. Last error: %s",
                        self.max_retries,
                        model_name,
                        exc,
                    )
                    break

                delay = self._compute_delay(attempt, _get_retry_after(exc))
                logger.warning(
                    "Transient API error on %s (attempt %d/%d): %s. Retrying in %.2fs...",
                    model_name,
                    attempt + 1,
                    self.max_retries,
                    exc,
                    delay,
                )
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
        )

        try:
            response = self._generate_with_retries(self.model, contents, config)
        except Exception as primary_exc:
            if (
                _is_transient_error(primary_exc)
                and self.fallback_model
                and self.fallback_model != self.model
            ):
                logger.warning(
                    "Primary model %s failed after retries; switching to fallback model %s",
                    self.model,
                    self.fallback_model,
                )
                response = self._generate_with_retries(
                    self.fallback_model, contents, config
                )
            else:
                raise

        if not response.function_calls:
            raise RuntimeError(
                f"Gemma 4 did not return a function call. Raw text: {response.text}"
            )

        fc = response.function_calls[0]
        args = dict(fc.args) if fc.args else {}
        return AgentAction(action=fc.name, **args)
