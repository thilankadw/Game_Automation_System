"""Network capture request and response schemas."""

from datetime import datetime
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

NetworkCaptureStatus = Literal[
    "starting",
    "running",
    "stopped",
    "failed",
]


class NetworkCaptureSessionCreate(BaseModel):
    """Payload for opening a catalog game or one CSV job."""

    game_id: int | None = Field(default=None, gt=0)
    game_name: str | None = Field(default=None, min_length=1, max_length=255)
    provider_name: str | None = Field(default=None, min_length=1, max_length=255)
    url: str | None = Field(default=None, min_length=1, max_length=2048)

    @model_validator(mode="after")
    def validate_source(self) -> "NetworkCaptureSessionCreate":
        """Require one valid source and reject credential-bearing URLs."""
        if self.game_id is not None:
            if (
                self.game_name is not None
                or self.provider_name is not None
                or self.url is not None
            ):
                raise ValueError(
                    "Use either a catalog game ID or a CSV game name and URL."
                )
            return self

        if (
            self.game_name is None
            or not self.game_name.strip()
            or (self.provider_name is not None and not self.provider_name.strip())
            or self.url is None
        ):
            raise ValueError("Provide a catalog game ID or both game_name and url.")
        try:
            parts = urlsplit(self.url)
        except ValueError as exc:
            raise ValueError("The game URL is invalid.") from exc
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
        ):
            raise ValueError(
                "The game URL must be HTTP(S) and must not contain credentials."
            )
        return self


class NetworkCaptureLogsDelete(BaseModel):
    """Session IDs whose traffic logs and summaries should be removed."""

    session_ids: list[str] = Field(min_length=1, max_length=500)


class NetworkCaptureSessionsDelete(BaseModel):
    """Session IDs whose complete capture history should be removed."""

    session_ids: list[str] = Field(min_length=1, max_length=500)


class NetworkCaptureSessionRead(BaseModel):
    """Progress and log details for a network capture session."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    game_id: int | None
    game_name: str
    provider_name: str = "Unknown Provider"
    url: str
    status: NetworkCaptureStatus
    record_count: int
    error: str | None
    warning: str | None
    log_filename: str
    log_files: list[str] = Field(default_factory=list)
    logs_deleted: bool = False
    preview_available: bool
    desktop_available: bool = False
    created_at: datetime
    finished_at: datetime | None
    reused: bool = False
