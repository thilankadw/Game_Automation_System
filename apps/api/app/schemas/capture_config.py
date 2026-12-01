"""Capture configuration schemas."""

from pydantic import BaseModel, Field


class CaptureConfigRead(BaseModel):
    """Viewport and browser mode shared by the capture tools."""

    width: int = Field(gt=0)
    height: int = Field(gt=0)
    headless: bool
