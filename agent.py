from datetime import datetime
from decimal import Decimal
from pathlib import Path
import time
from typing import Any, Callable, Optional
from urllib.parse import unquote, urlparse

from browser import BrowserController
from gemma_client import GemmaClient
from schemas import AgentAction, AgentRunResult, StepRecord, UIElement, VerificationResult
import verifier


PROJECT_ROOT = Path(__file__).resolve().parent
DEMO_SITE_DIR = (PROJECT_ROOT / "demo_site").resolve()
ALLOWED_LOCAL_HOSTS = {"localhost", "127.0.0.1"}


def validate_allowed_url(url: str) -> str:
    """Restrict navigation to approved local testing environments only."""
    if not url or not isinstance(url, str):
        raise ValueError("Target URL must be a non-empty string.")

    parsed = urlparse(url.strip())
    scheme = parsed.scheme.lower()

    if scheme in ("http", "https"):
        hostname = (parsed.hostname or "").lower()
        if hostname in ALLOWED_LOCAL_HOSTS:
            return url.strip()
        raise ValueError(
            f"Blocked URL {url!r}: only localhost / 127.0.0.1 HTTP(S) targets are allowed."
        )

    if scheme == "file":
        raw_path = unquote(parsed.path or "")
        if len(raw_path) >= 3 and raw_path[0] == "/" and raw_path[2] == ":":
            raw_path = raw_path[1:]
        resolved = Path(raw_path).resolve()
        try:
            resolved.relative_to(DEMO_SITE_DIR)
        except ValueError as exc:
            raise ValueError(
                f"Blocked file URL {url!r}: only files inside {DEMO_SITE_DIR} are allowed."
            ) from exc
        return url.strip()

    raise ValueError(
        f"Blocked URL scheme {scheme!r}: only local http(s) or demo_site file:// URLs are allowed."
    )


def _extract_item_quantities(state: dict[str, Any]) -> dict[str, int]:
    """Build {item_id: qty} map from a cart state dictionary."""
    quantities: dict[str, int] = {}
    for item in state.get("items", []):
        item_id = str(item.get("id", ""))
        raw_qty = item["qty_text"] if "qty_text" in item else item.get("qty")
        quantities[item_id] = verifier.parse_quantity(raw_qty)
    return quantities


class ReproAgent:
    """Foundation and single-step execution for autonomous bug reproduction."""

    def __init__(
        self,
        target_url: str,
        bug_report: str,
        max_steps: int = 15,
        max_duration_seconds: float = 180.0,
        evidence_dir: Optional[str | Path] = None,
        browser_controller: Optional[BrowserController] = None,
        gemma_client: Optional[GemmaClient] = None,
        verifier_fn: Optional[Callable[..., VerificationResult]] = None,
        cart_reader_fn: Optional[Callable[[Any], dict[str, Any]]] = None,
        event_callback: Optional[Callable[[str, dict[str, Any]], None]] = None,
        headless: bool = True,
    ):
        if not bug_report or not bug_report.strip():
            raise ValueError("bug_report must be a non-empty string.")
        if max_steps < 1:
            raise ValueError("max_steps must be at least 1.")
        if max_duration_seconds <= 0:
            raise ValueError("max_duration_seconds must be positive.")

        self.target_url = validate_allowed_url(target_url)
        self.bug_report = bug_report.strip()
        self.max_steps = max_steps
        self.max_duration_seconds = max_duration_seconds
        self.event_callback = event_callback

        if evidence_dir is None:
            run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
            self.evidence_dir = PROJECT_ROOT / "artifacts" / "screenshots" / run_id
        else:
            self.evidence_dir = Path(evidence_dir)
        self.evidence_dir.mkdir(parents=True, exist_ok=True)

        self.browser = browser_controller or BrowserController(
            headless=headless,
            url_validator=validate_allowed_url,
        )
        self.gemma = gemma_client or GemmaClient(
            event_callback=self._on_gemma_event if event_callback else None
        )
        if event_callback and getattr(self.gemma, "event_callback", None) is None:
            try:
                self.gemma.event_callback = self._on_gemma_event
            except Exception:
                pass
        self.verifier_fn = verifier_fn or verifier.verify_page
        self.cart_reader_fn = cart_reader_fn or verifier.read_cart_state

        # Execution history & before/after state tracking
        self.history: list[StepRecord] = []
        self.previous_cart_state: Optional[dict[str, Any]] = None
        self.current_cart_state: Optional[dict[str, Any]] = None
        self.active_coupon: Optional[str] = None
        self.coupon_applied_seen: bool = False
        self.previous_discount: Optional[Decimal] = None
        self.item_removed_after_coupon: bool = False
        self.last_verification: Optional[VerificationResult] = None

    def _emit(self, message: str, **payload: Any) -> None:
        if self.event_callback is not None:
            data = {"step": len(self.history) + 1, "max_steps": self.max_steps, **payload}
            self.event_callback(message, data)

    def _on_gemma_event(self, message: str) -> None:
        self._emit(message)

    def ensure_allowed_navigation(self, url: str) -> str:
        """Validate a URL before navigating or after detecting a browser redirect."""
        return validate_allowed_url(url)

    def _validate_action_against_observation(
        self, action: AgentAction, elements: list[UIElement]
    ) -> None:
        """Validate that the chosen action is legal for the current UI observation."""
        if action.action in ("click", "type"):
            valid_ids = {elem.element_id for elem in elements}
            if action.element_id not in valid_ids:
                raise ValueError(
                    f"Action {action.action} referenced unknown element_id={action.element_id}. "
                    f"Valid IDs: {sorted(valid_ids)}"
                )
        elif action.action == "navigate":
            self.ensure_allowed_navigation(action.url or "")

    def _update_state_tracking(
        self, before_state: dict[str, Any], after_state: dict[str, Any]
    ) -> None:
        """Track coupon lifecycle, discount retention, and item removal across a step."""
        before_coupon = verifier._detect_applied_coupon(before_state.get("coupon_status") or "")
        after_coupon = verifier._detect_applied_coupon(after_state.get("coupon_status") or "")
        before_discount = verifier.parse_discount_magnitude(before_state.get("discount_text"))
        after_discount = verifier.parse_discount_magnitude(after_state.get("discount_text"))

        # Reset removal tracking if coupon was cleared, changed, or newly applied
        if after_coupon is None or before_coupon != after_coupon:
            self.active_coupon = after_coupon
            self.coupon_applied_seen = after_coupon is not None
            self.item_removed_after_coupon = False
            self.previous_discount = after_discount if after_coupon is not None else None
            return

        # Coupon remained active across this step
        self.active_coupon = after_coupon
        self.coupon_applied_seen = True

        before_items = _extract_item_quantities(before_state)
        after_items = _extract_item_quantities(after_state)
        removed_ids = set(before_items.keys()) - set(after_items.keys())

        if removed_ids:
            self.item_removed_after_coupon = True
            self.previous_discount = before_discount
        elif self.item_removed_after_coupon and after_discount != self.previous_discount:
            # Discount was recalculated/changed after removal; no longer stale from before
            self.previous_discount = after_discount

    def step(self) -> StepRecord:
        """Execute one Observe-Reason-Act-Verify iteration and store a StepRecord."""
        step_num = len(self.history) + 1
        raw_path = self.evidence_dir / f"step_{step_num:02d}_raw.png"
        annotated_path = self.evidence_dir / f"step_{step_num:02d}_annotated.png"
        after_raw_path = self.evidence_dir / f"step_{step_num:02d}_after_raw.png"
        after_annotated_path = self.evidence_dir / f"step_{step_num:02d}_after_annotated.png"

        page = self.browser.page
        if page is None:
            raise RuntimeError("Browser is not started. Call browser.start() or use 'with agent:'.")

        # 1. Observe current UI and cart state
        elements = self.browser.capture_and_annotate(raw_path, annotated_path)
        self._emit(
            "Screenshot captured",
            raw_screenshot=str(raw_path),
            annotated_screenshot=str(annotated_path),
        )
        try:
            before_state = self.cart_reader_fn(page)
        except Exception as exc:
            msg = f"Failed to read cart state before action: {exc}"
            verification = VerificationResult(bug_reproduced=False, details=msg)
            record = StepRecord(
                step=step_num,
                action=AgentAction(action="finish", reasoning="DOM read error"),
                raw_screenshot=str(raw_path),
                annotated_screenshot=str(annotated_path),
                verification=verification,
                error=msg,
            )
            self.last_verification = verification
            self.history.append(record)
            return record

        # 2. Reason via Gemma 4
        try:
            action = self.gemma.decide_next_action(
                bug_report=self.bug_report,
                screenshot_path=annotated_path,
                elements=elements,
                history=list(self.history),
            )
        except Exception as exc:
            # API failure after GemmaClient retries/fallback are exhausted -> fatal
            raise RuntimeError(f"Gemma API failure at step {step_num}: {exc}") from exc

        resolved_selector: Optional[str] = None
        matched_text: str = ""
        if action.element_id is not None:
            matched = next(
                (e for e in elements if e.element_id == action.element_id), None
            )
            if matched is not None:
                resolved_selector = matched.selector
                matched_text = matched.text

        action_label = matched_text or action.action
        self._emit(f"Gemma selected {action.action} ({action_label})")

        try:
            self._validate_action_against_observation(action, elements)
            # 3. Act (execute exactly one action; finish() does not mean bug reproduced)
            if action.action != "finish":
                self.browser.execute_action(action)
                if getattr(page, "url", None):
                    self.ensure_allowed_navigation(page.url)
                self._emit("Browser action executed")
        except Exception as exc:
            # Recoverable action/validation error: feed back to Gemma via history
            msg = f"Action validation/execution failed: {exc}"
            verification = VerificationResult(bug_reproduced=False, details=msg)
            record = StepRecord(
                step=step_num,
                action=action,
                selector=resolved_selector,
                raw_screenshot=str(raw_path),
                annotated_screenshot=str(annotated_path),
                verification=verification,
                error=msg,
            )
            self.last_verification = verification
            self.history.append(record)
            return record

        # 4. Capture resulting state & run deterministic verification
        self.browser.capture_and_annotate(after_raw_path, after_annotated_path)
        self._emit(
            "Updated screenshot captured",
            raw_screenshot=str(after_raw_path),
            annotated_screenshot=str(after_annotated_path),
        )
        try:
            after_state = self.cart_reader_fn(page)
            self.previous_cart_state = before_state
            self.current_cart_state = after_state
            self._update_state_tracking(before_state, after_state)
            verification = self.verifier_fn(
                page, item_removed=self.item_removed_after_coupon
            )
            if (
                verification.bug_reproduced
                and self.previous_discount is not None
                and verifier.parse_discount_magnitude(after_state.get("discount_text"))
                != self.previous_discount
            ):
                verification = VerificationResult(
                    bug_reproduced=False,
                    expected=verification.expected,
                    actual=verification.actual,
                    details="Discount changed after item removal; old discount was not retained.",
                )
        except Exception as exc:
            verification = VerificationResult(
                bug_reproduced=False,
                details=f"Post-action verification error (missing/malformed DOM data): {exc}",
            )

        record = StepRecord(
            step=step_num,
            action=action,
            selector=resolved_selector,
            raw_screenshot=str(after_raw_path),
            annotated_screenshot=str(after_annotated_path),
            verification=verification,
        )
        self.last_verification = verification
        self.history.append(record)
        self._emit(
            "Cart verification completed",
            bug_reproduced=verification.bug_reproduced,
            details=verification.details,
        )
        return record

    def run(self) -> AgentRunResult:
        """Run the Observe-Reason-Act-Verify loop until a stopping condition is met."""
        start_time = time.perf_counter()
        if isinstance(self.gemma, GemmaClient):
            self.gemma.set_deadline(start_time + self.max_duration_seconds)
        status = "max_steps_reached"
        fatal_error: Optional[str] = None

        try:
            self.browser.start()
            self.browser.navigate(self.target_url)
            self._emit("Browser initialized")

            for _ in range(self.max_steps):
                if (time.perf_counter() - start_time) > self.max_duration_seconds:
                    status = "fatal_error"
                    fatal_error = (
                        f"Execution deadline exceeded ({self.max_duration_seconds:.1f}s)."
                    )
                    self._emit(fatal_error)
                    break

                record = self.step()

                if record.verification.bug_reproduced:
                    status = "reproduced"
                    break

                if record.action.action == "finish" and record.error is None:
                    status = "finished_unverified"
                    break
            else:
                status = "max_steps_reached"
        except Exception as exc:
            status = "fatal_error"
            fatal_error = str(exc)
        finally:
            self.close()

        duration = round(time.perf_counter() - start_time, 3)
        return AgentRunResult(
            status=status,
            bug_reproduced=(status == "reproduced"),
            verification=self.last_verification,
            step_count=len(self.history),
            duration_seconds=duration,
            evidence_dir=str(self.evidence_dir),
            history=self.history,
            error=fatal_error,
        )

    def close(self) -> None:
        """Safely release Playwright browser resources."""
        if self.browser is not None:
            self.browser.close()

    def __enter__(self) -> "ReproAgent":
        self.browser.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()
