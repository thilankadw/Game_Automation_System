"""OCR run and spin reading request/response schemas."""

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

OcrRunStatus = Literal[
    "starting",
    "running",
    "completed",
    "failed",
    "cancelled",
]


class OcrRunCreate(BaseModel):
    """Payload for extracting values from a stored screenshot session."""

    session_id: str = Field(min_length=1, max_length=128)


class OcrRunRead(BaseModel):
    """Progress details for one OCR extraction run."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    game_id: int
    game_name: str
    session_id: str
    roi_set_id: int
    roi_set_name: str
    total_spins: int
    processed_spins: int
    recognized_spins: int
    status: OcrRunStatus
    error: str | None
    created_at: datetime
    finished_at: datetime | None


class OcrSpinReadingRead(BaseModel):
    """Balance, bet, and win values stored for one screenshot frame."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    game_id: int
    session_id: str
    spin_number: int
    balance: float | None
    bet: float | None
    win: float | None
    balance_text: str | None
    bet_text: str | None
    win_text: str | None
    is_freespin: bool
    screenshot_path: str
    created_at: datetime


class OcrSpinReadingUpdate(BaseModel):
    """Corrections an operator can apply to one extracted reading.

    Amounts accept ``None`` so a value that OCR read incorrectly can be
    cleared. Omitting a field leaves the stored value unchanged.
    """

    balance: Decimal | None = Field(default=None, ge=0)
    bet: Decimal | None = Field(default=None, ge=0)
    win: Decimal | None = Field(default=None, ge=0)
    is_freespin: bool | None = None


class OcrSessionBetUpdate(BaseModel):
    """A fixed bet amount to store on every active reading in a session."""

    bet: Decimal = Field(ge=0)


class OcrSessionBetUpdateResult(BaseModel):
    """How many readings a session-wide bet correction updated."""

    updated_count: int


class OcrSessionSummaryRead(BaseModel):
    """Aggregate reading totals for one stored screenshot session."""

    model_config = ConfigDict(from_attributes=True)

    session_id: str
    reading_count: int
    freespin_count: int
    latest_reading_at: datetime


class OcrBalanceCheckItemRead(BaseModel):
    """Expected balance and outcome for one stored reading."""

    reading_id: int
    spin_number: int
    status: Literal["match", "mismatch", "unavailable"]
    balance: float | None
    prev_balance: float | None
    expected_balance: float | None
    difference: float | None
    message: str | None


class OcrBalanceCheckRead(BaseModel):
    """Balance mismatch results for every active reading in a session."""

    session_id: str
    formula: str
    total_count: int
    matched_count: int
    mismatched_count: int
    unavailable_count: int
    items: list[OcrBalanceCheckItemRead]


class OcrDeletedSpinReadingRead(OcrSpinReadingRead):
    """A soft-deleted reading that can still be restored."""

    deleted_at: datetime


class OcrSpinReadingPage(BaseModel):
    """A page of stored OCR spin readings."""

    items: list[OcrSpinReadingRead]
    total: int
    skip: int
    limit: int
