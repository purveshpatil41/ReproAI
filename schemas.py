from typing import Literal, Optional
from pydantic import BaseModel, Field, model_validator


ActionType = Literal["click", "type", "scroll", "navigate", "finish"]
ScrollDirection = Literal["up", "down"]


class BoundingBox(BaseModel):
    """Pixel coordinates of a DOM element on the viewport."""

    x: float
    y: float
    width: float
    height: float


class UIElement(BaseModel):
    """Interactive DOM element discovered for Set-of-Mark grounding."""

    element_id: int = Field(..., ge=1, description="1-based Set-of-Mark ID")
    tag: str
    text: str = ""
    selector: str = ""
    bbox: BoundingBox


class AgentAction(BaseModel):
    """Structured browser action selected by Gemma 4."""

    action: ActionType
    element_id: Optional[int] = Field(default=None, ge=1)
    text: Optional[str] = None
    direction: Optional[ScrollDirection] = None
    url: Optional[str] = None
    reasoning: str = ""

    @model_validator(mode="after")
    def validate_required_fields(self) -> "AgentAction":
        if self.action == "click" and self.element_id is None:
            raise ValueError("'click' action requires 'element_id'")
        if self.action == "type" and (self.element_id is None or self.text is None):
            raise ValueError("'type' action requires both 'element_id' and 'text'")
        if self.action == "scroll" and self.direction is None:
            raise ValueError("'scroll' action requires 'direction' ('up' or 'down')")
        if self.action == "navigate" and not self.url:
            raise ValueError("'navigate' action requires 'url'")
        return self


class VerificationResult(BaseModel):
    """Deterministic assertion result from verifier.py."""

    bug_reproduced: bool = False
    bug_name: Optional[str] = None
    expected: Optional[str] = None
    actual: Optional[str] = None
    details: str = ""


class StepRecord(BaseModel):
    """Single Observe-Reason-Act-Verify step in the agent's history."""

    step: int = Field(..., ge=1)
    action: AgentAction
    selector: Optional[str] = None
    raw_screenshot: str
    annotated_screenshot: str
    verification: VerificationResult
    error: Optional[str] = None


RunStatus = Literal["reproduced", "finished_unverified", "max_steps_reached", "fatal_error"]


class AgentRunResult(BaseModel):
    """Structured outcome of a full ReproAgent.run() execution."""

    status: RunStatus
    bug_reproduced: bool = False
    verification: Optional[VerificationResult] = None
    step_count: int = Field(default=0, ge=0)
    duration_seconds: float = Field(default=0.0, ge=0.0)
    evidence_dir: str
    history: list[StepRecord] = Field(default_factory=list)
    error: Optional[str] = None
