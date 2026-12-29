import json
from pathlib import Path
from typing import Any, Optional

from schemas import AgentRunResult


PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_REPORTS_DIR = PROJECT_ROOT / "artifacts" / "reports"


def build_json_report(
    result: AgentRunResult,
    target_url: str,
    bug_report: str,
) -> dict[str, Any]:
    """Convert an AgentRunResult into a deterministic JSON-serializable report dict."""
    verification_data = (
        result.verification.model_dump() if result.verification is not None else None
    )

    steps_data = []
    for rec in result.history:
        steps_data.append(
            {
                "step": rec.step,
                "action": rec.action.model_dump(),
                "raw_screenshot": rec.raw_screenshot,
                "annotated_screenshot": rec.annotated_screenshot,
                "verification": rec.verification.model_dump(),
                "error": rec.error,
            }
        )

    return {
        "bug_report": bug_report,
        "target_url": target_url,
        "status": result.status,
        "bug_reproduced": result.bug_reproduced,
        "step_count": result.step_count,
        "duration_seconds": result.duration_seconds,
        "evidence_dir": result.evidence_dir,
        "error": result.error,
        "verification": verification_data,
        "steps": steps_data,
    }


def build_markdown_report(
    result: AgentRunResult,
    target_url: str,
    bug_report: str,
) -> str:
    """Convert an AgentRunResult into a deterministic Markdown bug report."""
    lines: list[str] = [
        "# ReproAI Bug Reproduction Report",
        "",
        "## Summary",
        f"- **Status**: `{result.status}`",
        f"- **Bug Reproduced**: `{result.bug_reproduced}`",
        f"- **Target URL**: `{target_url}`",
        f"- **Steps Executed**: {result.step_count}",
        f"- **Duration**: {result.duration_seconds}s",
        f"- **Evidence Directory**: `{result.evidence_dir}`",
        "",
        "## Bug Report",
        f"> {bug_report}",
        "",
        "## Verification & Expected vs. Actual Behavior",
    ]

    if result.verification is not None:
        v = result.verification
        lines.extend(
            [
                f"- **Bug Name**: `{v.bug_name or 'N/A'}`",
                f"- **Expected**: `{v.expected or 'N/A'}`",
                f"- **Actual**: `{v.actual or 'N/A'}`",
                f"- **Details**: {v.details}",
            ]
        )
    else:
        lines.append("- No verification result recorded.")

    if result.error:
        lines.extend(
            [
                "",
                "## Run Error",
                f"```text\n{result.error}\n```",
            ]
        )

    lines.extend(["", "## Step-by-Step Action History"])
    if not result.history:
        lines.append("- No steps were executed.")
    else:
        for rec in result.history:
            act = rec.action
            params = []
            if act.element_id is not None:
                params.append(f"element_id={act.element_id}")
            if act.text is not None:
                params.append(f"text={act.text!r}")
            if act.direction is not None:
                params.append(f"direction={act.direction!r}")
            if act.url is not None:
                params.append(f"url={act.url!r}")
            param_str = ", ".join(params)

            lines.extend(
                [
                    f"### Step {rec.step}: `{act.action}({param_str})`",
                    f"- **Reasoning**: {act.reasoning or 'N/A'}",
                    f"- **Verification**: `bug_reproduced={rec.verification.bug_reproduced}` — {rec.verification.details}",
                    f"- **Screenshots**: raw=`{rec.raw_screenshot}`, annotated=`{rec.annotated_screenshot}`",
                ]
            )
            if rec.error:
                lines.append(f"- **Step Error**: {rec.error}")

    lines.append("")
    return "\n".join(lines)


def save_reports(
    result: AgentRunResult,
    target_url: str,
    bug_report: str,
    output_dir: Optional[str | Path] = None,
    prefix: str = "report",
) -> tuple[Path, Path]:
    """Write deterministic JSON and Markdown reports to disk and return (json_path, md_path)."""
    target_dir = Path(output_dir) if output_dir is not None else DEFAULT_REPORTS_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    json_path = target_dir / f"{prefix}.json"
    md_path = target_dir / f"{prefix}.md"

    json_payload = build_json_report(result, target_url=target_url, bug_report=bug_report)
    md_payload = build_markdown_report(result, target_url=target_url, bug_report=bug_report)

    json_path.write_text(json.dumps(json_payload, indent=2), encoding="utf-8")
    md_path.write_text(md_payload, encoding="utf-8")

    return json_path, md_path
