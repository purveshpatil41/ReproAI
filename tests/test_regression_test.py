from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from regression_test import generate_regression_test, save_regression_test
from schemas import AgentAction, AgentRunResult, StepRecord, VerificationResult


def _make_verified_run_result() -> AgentRunResult:
    v_ok = VerificationResult(bug_reproduced=False, details="OK")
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
            selector="#add-headphones",
            raw_screenshot="raw1.png",
            annotated_screenshot="ann1.png",
            verification=v_ok,
        ),
        StepRecord(
            step=2,
            action=AgentAction(action="click", element_id=2, reasoning="Add keyboard"),
            selector="#add-keyboard",
            raw_screenshot="raw2.png",
            annotated_screenshot="ann2.png",
            verification=v_ok,
        ),
        StepRecord(
            step=3,
            action=AgentAction(action="type", element_id=9, text="SAVE20", reasoning="Enter coupon"),
            selector="#coupon-input",
            raw_screenshot="raw3.png",
            annotated_screenshot="ann3.png",
            verification=v_ok,
        ),
        StepRecord(
            step=4,
            action=AgentAction(action="click", element_id=10, reasoning="Apply coupon"),
            selector="#apply-coupon-btn",
            raw_screenshot="raw4.png",
            annotated_screenshot="ann4.png",
            verification=v_ok,
        ),
        StepRecord(
            step=5,
            action=AgentAction(action="click", element_id=6, reasoning="Remove headphones"),
            selector="#remove-headphones",
            raw_screenshot="raw5.png",
            annotated_screenshot="ann5.png",
            verification=v_bug,
        ),
    ]
    return AgentRunResult(
        status="reproduced",
        bug_reproduced=True,
        verification=v_bug,
        step_count=5,
        duration_seconds=4.2,
        evidence_dir="artifacts/screenshots/test",
        history=steps,
    )


def test_refuses_generation_when_bug_not_reproduced():
    unverified = AgentRunResult(
        status="finished_unverified",
        bug_reproduced=False,
        verification=VerificationResult(bug_reproduced=False, details="No bug"),
        step_count=1,
        duration_seconds=1.0,
        evidence_dir="artifacts/screenshots/test",
        history=[],
    )
    with pytest.raises(ValueError, match="verified bug reproductions"):
        generate_regression_test(unverified, "http://localhost:8000")


def test_generated_regression_test_fails_on_buggy_site_and_passes_after_fix(tmp_path):
    result = _make_verified_run_result()

    # 1. Run generated test against the buggy demo_site -> MUST FAIL ($44.00 != $64.00)
    buggy_url = Path("demo_site/index.html").resolve().as_uri()
    buggy_test_file = save_regression_test(result, buggy_url, tmp_path / "test_buggy.py")
    proc_buggy = subprocess.run(
        [sys.executable, "-m", "pytest", str(buggy_test_file)],
        capture_output=True,
        text=True,
    )
    assert proc_buggy.returncode != 0
    assert "$44.00" in proc_buggy.stdout

    # 2. Copy demo_site to tmp_path, fix removeFromCart(), and run generated test -> MUST PASS
    fixed_site_dir = tmp_path / "fixed_demo_site"
    shutil.copytree("demo_site", fixed_site_dir)
    script_path = fixed_site_dir / "script.js"
    script_text = script_path.read_text(encoding="utf-8")
    fixed_text = script_text.replace(
        "function removeFromCart(id) {\n  cart = cart.filter((item) => item.id !== id);",
        "function removeFromCart(id) {\n  cart = cart.filter((item) => item.id !== id);\n  if (appliedCoupon === 'SAVE20') { discountAmount = getSubtotal() * 0.2; }",
    )
    assert fixed_text != script_text
    script_path.write_text(fixed_text, encoding="utf-8")

    fixed_url = (fixed_site_dir / "index.html").resolve().as_uri()
    fixed_test_file = save_regression_test(result, fixed_url, tmp_path / "test_fixed.py")
    proc_fixed = subprocess.run(
        [sys.executable, "-m", "pytest", str(fixed_test_file)],
        capture_output=True,
        text=True,
    )
    assert proc_fixed.returncode == 0, proc_fixed.stdout + proc_fixed.stderr
