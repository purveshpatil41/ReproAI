import json
from pathlib import Path

from report import build_json_report, build_markdown_report, save_reports
from schemas import AgentAction, AgentRunResult, StepRecord, VerificationResult


def _make_reproduced_result() -> AgentRunResult:
    v_ok = VerificationResult(
        bug_reproduced=False,
        expected="$144.00",
        actual="$144.00",
        details="Cart subtotal, discount, and total are correct ($144.00).",
    )
    v_bug = VerificationResult(
        bug_reproduced=True,
        bug_name="stale_discount_after_item_removal",
        expected="$64.00",
        actual="$44.00",
        details="Stale SAVE20 discount detected after item removal.",
    )
    steps = [
        StepRecord(
            step=1,
            action=AgentAction(action="click", element_id=1, reasoning="Add headphones"),
            raw_screenshot="artifacts/screenshots/run1/step_01_after_raw.png",
            annotated_screenshot="artifacts/screenshots/run1/step_01_after_annotated.png",
            verification=v_ok,
        ),
        StepRecord(
            step=2,
            action=AgentAction(action="click", element_id=6, reasoning="Remove headphones"),
            raw_screenshot="artifacts/screenshots/run1/step_02_after_raw.png",
            annotated_screenshot="artifacts/screenshots/run1/step_02_after_annotated.png",
            verification=v_bug,
        ),
    ]
    return AgentRunResult(
        status="reproduced",
        bug_reproduced=True,
        verification=v_bug,
        step_count=2,
        duration_seconds=3.45,
        evidence_dir="artifacts/screenshots/run1",
        history=steps,
    )


def test_build_reports_for_reproduced_run(tmp_path):
    result = _make_reproduced_result()
    url = "file:///C:/ReproAI/demo_site/index.html"
    bug = "The cart total becomes incorrect when I apply a discount coupon and remove an item."

    json_path, md_path = save_reports(
        result, target_url=url, bug_report=bug, output_dir=tmp_path, prefix="repro"
    )

    assert json_path.exists()
    assert md_path.exists()

    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data["status"] == "reproduced"
    assert data["bug_reproduced"] is True
    assert data["step_count"] == 2
    assert data["duration_seconds"] == 3.45
    assert data["verification"]["expected"] == "$64.00"
    assert data["verification"]["actual"] == "$44.00"
    assert len(data["steps"]) == 2

    md = md_path.read_text(encoding="utf-8")
    assert "stale_discount_after_item_removal" in md
    assert "$64.00" in md
    assert "$44.00" in md
    assert "step_02_after_annotated.png" in md


def test_build_reports_for_failed_run():
    v_step1 = VerificationResult(
        bug_reproduced=False,
        expected="$100.00",
        actual="$100.00",
        details="Cart subtotal, discount, and total are correct ($100.00).",
    )
    result = AgentRunResult(
        status="fatal_error",
        bug_reproduced=False,
        verification=v_step1,
        step_count=1,
        duration_seconds=164.2,
        evidence_dir="artifacts/screenshots/run_fail",
        history=[
            StepRecord(
                step=1,
                action=AgentAction(action="click", element_id=1, reasoning="Add item"),
                raw_screenshot="artifacts/screenshots/run_fail/step_01_after_raw.png",
                annotated_screenshot="artifacts/screenshots/run_fail/step_01_after_annotated.png",
                verification=v_step1,
            )
        ],
        error="Gemma API failure at step 2: 503 UNAVAILABLE",
    )

    data = build_json_report(result, target_url="http://localhost:8000", bug_report="Cart bug")
    assert data["status"] == "fatal_error"
    assert data["bug_reproduced"] is False
    assert "503 UNAVAILABLE" in data["error"]

    md = build_markdown_report(result, target_url="http://localhost:8000", bug_report="Cart bug")
    assert "fatal_error" in md
    assert "## Run Error" in md
    assert "503 UNAVAILABLE" in md
