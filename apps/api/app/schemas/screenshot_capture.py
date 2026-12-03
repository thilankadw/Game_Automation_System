"""Screenshot capture session request and response schemas."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CaptureStatus = Literal[
    "starting",
    "running",
    "completed",
    "failed",
    "cancelled",
]


class ScreenshotCaptureSessionCreate(BaseModel):
    """Payload for starting an automated screenshot capture.

    ``preview_only`` opens the game and streams live frames without clicking
    spins or saving screenshots. The ROI editor uses it so drawing works even
    when a provider refuses to render inside an iframe.
    """

    game_id: int = Field(gt=0)
    preview_only: bool = False


class ScreenshotCaptureInput(BaseModel):
    """Mouse, wheel, or keyboard input for an embedded capture browser."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["click", "press", "type", "scroll"]
    x: float | None = Field(default=None, ge=0, le=1)
    y: float | None = Field(default=None, ge=0, le=1)
    key: str | None = Field(default=None, min_length=1, max_length=20)
    text: str | None = Field(default=None, max_length=1000)
    delta_x: float = Field(default=0, ge=-2000, le=2000)
    delta_y: float = Field(default=0, ge=-2000, le=2000)

    @model_validator(mode="after")
    def validate_action_payload(self) -> "ScreenshotCaptureInput":
        """Require the fields used by the selected input action."""
        if self.action == "click" and (self.x is None or self.y is None):
            raise ValueError("Click input requires normalized x and y.")
        if self.action == "press" and self.key is None:
            raise ValueError("Key press input requires a key.")
        if self.action == "type" and self.text is None:
            raise ValueError("Text input requires text.")
        if self.action == "scroll":
            if self.x is None or self.y is None:
                raise ValueError("Scroll input requires normalized x and y.")
            if self.delta_x == 0 and self.delta_y == 0:
                raise ValueError("Scroll input requires a non-zero delta.")
        return self


class ScreenshotCaptureSessionRead(BaseModel):
    """Progress and output details for a screenshot capture session."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    game_id: int
    game_name: str
    url: str
    roi_set_id: int
    roi_set_name: str
    preview_only: bool = False
    total_spins: int
    spin_wait_seconds: int
    completed_spins: int
    status: CaptureStatus
    error: str | None
    output_path: str
    latest_screenshot: str | None
    preview_available: bool
    created_at: datetime
    finished_at: datetime | None
    reused: bool = False


class StoredScreenshotSessionRead(BaseModel):
    """A capture folder persisted on disk with its screenshot URLs."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    created_at: datetime
    screenshot_count: int
    width: int
    height: int
    screenshots: list[str]
    ocr_reading_count: int = 0

