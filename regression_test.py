from pathlib import Path

from schemas import AgentRunResult


def generate_regression_test(result: AgentRunResult, target_url: str) -> str:
    """Deterministically generate a Playwright pytest regression test for a verified bug."""
    if not result.bug_reproduced or result.status != "reproduced":
        raise ValueError(
            "Regression tests can only be generated for verified bug reproductions."
        )
    if result.verification is None or not result.verification.expected:
        raise ValueError(
            "Verified reproduction must include expected behavior for regression assertions."
        )

    lines: list[str] = [
        "from playwright.sync_api import sync_playwright",
        "",
        "",
        "def test_regression_reproai():",
        f"    target_url = {target_url!r}",
        "    with sync_playwright() as p:",
        "        browser = p.chromium.launch(headless=True)",
        "        page = browser.new_page(viewport={'width': 1280, 'height': 720})",
        "        try:",
        "            page.goto(target_url, wait_until='domcontentloaded')",
    ]

    for rec in result.history:
        if rec.error is not None:
            continue
        act = rec.action
        if act.action == "click":
            if not rec.selector:
                raise ValueError(f"Missing resolved CSS selector for click at step {rec.step}")
            lines.append(f"            page.locator({rec.selector!r}).first.click()")
        elif act.action == "type":
            if not rec.selector:
                raise ValueError(f"Missing resolved CSS selector for type at step {rec.step}")
            lines.append(
                f"            page.locator({rec.selector!r}).first.fill({(act.text or '')!r})"
            )
        elif act.action == "scroll":
            delta_y = 500 if act.direction == "down" else -500
            lines.append(f"            page.mouse.wheel(0, {delta_y})")
        elif act.action == "navigate" and act.url:
            lines.append(
                f"            page.goto({act.url!r}, wait_until='domcontentloaded')"
            )

    expected_total = result.verification.expected
    lines.extend(
        [
            "            actual_total = page.locator('#total-value').inner_text().strip()",
            f"            expected_total = {expected_total!r}",
            "            assert actual_total == expected_total, (",
            "                f'Expected total {expected_total!r}, got {actual_total!r}'",
            "            )",
            "        finally:",
            "            browser.close()",
            "",
        ]
    )
    return "\n".join(lines)


def save_regression_test(
    result: AgentRunResult,
    target_url: str,
    output_path: str | Path,
) -> Path:
    """Write the generated Playwright regression test to disk and return its Path."""
    code = generate_regression_test(result, target_url=target_url)
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(code, encoding="utf-8")
    return out
