from datetime import datetime
import json
from pathlib import Path

import streamlit as st

from agent import ReproAgent
from gemma_client import GemmaClient
from regression_test import generate_regression_test
from report import build_json_report, build_markdown_report, save_reports
from schemas import AgentAction, AgentRunResult, UIElement


DEFAULT_DEMO_URL = Path("demo_site/index.html").resolve().as_uri()
DEFAULT_BUG_REPORT = (
    "The cart total becomes incorrect when I apply a discount coupon and remove an item."
)


class SimulatedGemmaClient:
    """Deterministic simulated client for offline/API-outage demonstrations."""

    def __init__(self, event_callback=None):
        self.event_callback = event_callback

    def _emit(self, message: str) -> None:
        if self.event_callback is not None:
            self.event_callback(message)

    @staticmethod
    def _find_id(elements: list[UIElement], selector_substr: str) -> int:
        for elem in elements:
            if selector_substr in elem.selector:
                return elem.element_id
        raise ValueError(f"Simulated client could not find element matching {selector_substr!r}")

    def decide_next_action(self, bug_report, screenshot_path, elements, history) -> AgentAction:
        self._emit("Waiting for simulated model response...")
        step = len(history) + 1
        if step == 1:
            return AgentAction(
                action="click",
                element_id=self._find_id(elements, "add-headphones"),
                reasoning="[Simulated] Add Wireless Headphones ($100) to cart.",
            )
        if step == 2:
            return AgentAction(
                action="click",
                element_id=self._find_id(elements, "add-keyboard"),
                reasoning="[Simulated] Add Mechanical Keyboard ($80) to cart.",
            )
        if step == 3:
            return AgentAction(
                action="type",
                element_id=self._find_id(elements, "coupon-input"),
                text="SAVE20",
                reasoning="[Simulated] Enter discount coupon SAVE20.",
            )
        if step == 4:
            return AgentAction(
                action="click",
                element_id=self._find_id(elements, "apply-coupon-btn"),
                reasoning="[Simulated] Apply coupon SAVE20.",
            )
        if step == 5:
            return AgentAction(
                action="click",
                element_id=self._find_id(elements, "remove-headphones"),
                reasoning="[Simulated] Remove Wireless Headphones to verify discount recalculation.",
            )
        return AgentAction(
            action="finish",
            reasoning="[Simulated] Completed reproduction sequence.",
        )


def main() -> None:
    st.set_page_config(page_title="ReproAI — Autonomous Bug Reproduction", layout="wide")
    st.title("ReproAI — Autonomous Visual Bug Reproduction")
    st.caption(
        "Set-of-Mark visual grounding + Gemma 4 + Playwright + deterministic verification"
    )

    if "is_running" not in st.session_state:
        st.session_state["is_running"] = False

    with st.sidebar:
        st.header("Configuration")
        target_url = st.text_input("Target Website URL", value=DEFAULT_DEMO_URL)
        bug_report = st.text_area("Bug Report", value=DEFAULT_BUG_REPORT, height=110)
        max_steps = st.number_input("Max Steps", min_value=1, max_value=25, value=15, step=1)
        max_duration = st.number_input(
            "Overall Deadline (seconds)", min_value=15, max_value=600, value=180, step=15
        )
        headless = st.checkbox("Headless Browser", value=True)
        simulated_mode = st.checkbox(
            "Simulated Demo Mode (API Outage Fallback)",
            value=False,
            help="Uses deterministic simulated actions instead of live Gemma 4 API calls.",
        )
        run_clicked = st.button(
            "Start Investigation",
            type="primary",
            use_container_width=True,
            disabled=st.session_state["is_running"],
        )

    if simulated_mode:
        st.warning(
            "**Simulated Demo Mode is active** — actions are simulated locally instead of calling the live Gemma 4 API."
        )

    if run_clicked and not st.session_state["is_running"]:
        st.session_state["is_running"] = True
        run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        evidence_dir = Path("artifacts") / "screenshots" / f"ui_{run_id}"
        reports_dir = Path("artifacts") / "reports" / f"ui_{run_id}"

        live_logs: list[str] = []
        st.subheader("Live Investigation")
        step_header = st.empty()
        progress_bar = st.progress(0.0)
        live_col1, live_col2 = st.columns([1.2, 1])
        with live_col1:
            log_box = st.empty()
        with live_col2:
            screenshot_box = st.empty()

        def on_event(message: str, payload: dict) -> None:
            step = min(int(payload.get("step", 1)), int(max_steps))
            total = int(payload.get("max_steps", max_steps))
            ts = datetime.now().strftime("%H:%M:%S")
            live_logs.append(f"`[{ts}]` Step {step}/{total} — {message}")

            step_header.markdown(f"**Step {step} of {total}** — {message}")
            progress_bar.progress(min(step / max(total, 1), 1.0))
            log_box.markdown("\n\n".join(live_logs[-14:]))

            ann_path = payload.get("annotated_screenshot")
            if ann_path and Path(ann_path).exists():
                screenshot_box.image(
                    str(ann_path),
                    caption=f"Live View (Step {step})",
                )

        try:
            gemma = (
                SimulatedGemmaClient()
                if simulated_mode
                else GemmaClient(request_timeout_seconds=30.0)
            )
            agent = ReproAgent(
                target_url=target_url,
                bug_report=bug_report,
                max_steps=int(max_steps),
                max_duration_seconds=float(max_duration),
                evidence_dir=evidence_dir,
                gemma_client=gemma,
                event_callback=on_event,
                headless=headless,
            )
            result = agent.run()
            json_path, md_path = save_reports(
                result,
                target_url=target_url,
                bug_report=bug_report,
                output_dir=reports_dir,
                prefix="report",
            )

            st.session_state["last_result"] = result
            st.session_state["last_url"] = target_url
            st.session_state["last_bug"] = bug_report
            st.session_state["last_logs"] = live_logs
            st.session_state["last_reports"] = (str(json_path), str(md_path))
        except Exception as exc:
            st.session_state["last_logs"] = live_logs
            st.error(f"Investigation failed to start: {exc}")
        finally:
            st.session_state["is_running"] = False

    result: AgentRunResult | None = st.session_state.get("last_result")
    if result is None:
        st.info(
            "Configure the target URL and bug report in the sidebar, then click **Start Investigation**."
        )
        return

    # Execution Metrics
    st.subheader("Execution Summary")
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Status", result.status)
    col2.metric("Bug Reproduced", "Yes" if result.bug_reproduced else "No")
    col3.metric("Steps", result.step_count)
    col4.metric("Duration", f"{result.duration_seconds}s")

    if result.error:
        st.error(f"**Run Error:** {result.error}")

    # Expected vs Actual Behavior
    st.subheader("Verification (Expected vs. Actual)")
    if result.verification is not None:
        v = result.verification
        vcol1, vcol2 = st.columns(2)
        vcol1.metric("Expected Total", v.expected or "N/A")
        vcol2.metric("Actual Total", v.actual or "N/A")
        st.write(f"**Details:** {v.details}")
    else:
        st.write("No verification data recorded.")

    # Preserved Execution Logs
    saved_logs: list[str] = st.session_state.get("last_logs", [])
    if saved_logs:
        with st.expander("Execution Logs", expanded=(result.status == "fatal_error")):
            st.markdown("\n\n".join(saved_logs))

    # Downloads
    st.subheader("Artifacts & Downloads")
    saved_url = st.session_state.get("last_url", target_url)
    saved_bug = st.session_state.get("last_bug", bug_report)
    md_text = build_markdown_report(result, target_url=saved_url, bug_report=saved_bug)
    json_text = json.dumps(
        build_json_report(result, target_url=saved_url, bug_report=saved_bug), indent=2
    )

    dcol1, dcol2, dcol3 = st.columns(3)
    dcol1.download_button(
        "Download Markdown Report (.md)",
        data=md_text,
        file_name="reproai_report.md",
        mime="text/markdown",
        use_container_width=True,
    )
    dcol2.download_button(
        "Download JSON Report (.json)",
        data=json_text,
        file_name="reproai_report.json",
        mime="application/json",
        use_container_width=True,
    )
    if result.bug_reproduced:
        reg_code = generate_regression_test(result, target_url=saved_url)
        dcol3.download_button(
            "Download Regression Test (.py)",
            data=reg_code,
            file_name="test_reproai_regression.py",
            mime="text/x-python",
            use_container_width=True,
        )
    else:
        dcol3.info("Regression test is generated only for verified bug reproductions.")

    # Action History & Screenshots
    st.subheader("Action History & Screenshots")
    st.caption(f"Evidence directory: `{result.evidence_dir}`")
    if not result.history:
        st.write("No steps were recorded.")
        return

    for rec in result.history:
        act = rec.action
        label = (
            f"Step {rec.step}: {act.action}"
            f"{f' (element {act.element_id})' if act.element_id else ''}"
            f" — {'BUG REPRODUCED' if rec.verification.bug_reproduced else 'OK' if not rec.error else 'ERROR'}"
        )
        with st.expander(label, expanded=(rec.step == len(result.history))):
            st.write(f"**Reasoning:** {act.reasoning or 'N/A'}")
            if rec.selector:
                st.write(f"**Resolved Selector:** `{rec.selector}`")
            st.write(f"**Verification:** {rec.verification.details}")
            if rec.error:
                st.error(f"**Step Error:** {rec.error}")

            sc1, sc2 = st.columns(2)
            ann_path = Path(rec.annotated_screenshot)
            raw_path = Path(rec.raw_screenshot)
            if ann_path.exists():
                sc1.image(str(ann_path), caption=f"Step {rec.step} Annotated (Set-of-Mark)")
            if raw_path.exists():
                sc2.image(str(raw_path), caption=f"Step {rec.step} Raw")


if __name__ == "__main__":
    main()
