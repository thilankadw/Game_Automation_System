"""Game request and response schemas."""

from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.roi import RoiSetCreate, RoiSetRead
from app.services.balance_formula import (
    DEFAULT_BALANCE_FORMULA,
    FormulaError,
)
from app.services.balance_formula import (
    validate_formula as _validate_formula_syntax,
)


def _validate_balance_formula(value: str) -> str:
    """Validate an operator-entered balance formula.

    Args:
        value: Formula to validate.

    Returns:
        The unchanged formula when it can be parsed.

    Raises:
        ValueError: If the formula uses unsupported syntax or variables.
    """
    try:
        _validate_formula_syntax(value)
    except FormulaError as exc:
        raise ValueError(str(exc)) from exc
    return value


class GameBase(BaseModel):
    """Fields shared by game schemas."""

    name: str = Field(min_length=1, max_length=255)
    number_of_spins: int = Field(default=1000, ge=0)
    spin_wait_seconds: int = Field(default=12, ge=0)
    url: str = Field(min_length=1, max_length=2048)
    game_provider_id: int = Field(gt=0)
    balance_check_formula: str = Field(
        default=DEFAULT_BALANCE_FORMULA,
        min_length=1,
        max_length=512,
    )

    @field_validator("balance_check_formula")
    @classmethod
    def _valid_balance_formula(cls, value: str) -> str:
        """Reject formulas the session check cannot evaluate."""
        return _validate_balance_formula(value)


class GameCreate(GameBase):
    """Payload for creating a game.

    Provide either an existing provider ROI set through ``roi_set_id`` or a
    new set through ``roi_set``. A new set is also added to the provider.
    """

    roi_set_id: int | None = Field(default=None, gt=0)
    roi_set: RoiSetCreate | None = None

    @model_validator(mode="after")
    def _single_roi_source(self) -> "GameCreate":
        """Reject payloads that select and create a ROI set at once."""
        if self.roi_set_id is not None and self.roi_set is not None:
            raise ValueError("Provide either roi_set_id or roi_set, not both")
        return self


class GameUpdate(BaseModel):
    """Payload for updating a game. Omitted fields are left unchanged."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    number_of_spins: int | None = Field(default=None, ge=0)
    spin_wait_seconds: int | None = Field(default=None, ge=0)
    url: str | None = Field(default=None, min_length=1, max_length=2048)
    game_provider_id: int | None = Field(default=None, gt=0)
    roi_set_id: int | None = Field(default=None, gt=0)
    roi_set: RoiSetCreate | None = None
    balance_check_formula: str | None = Field(
        default=None,
        min_length=1,
        max_length=512,
    )

    @field_validator("balance_check_formula")
    @classmethod
    def _valid_balance_formula(cls, value: str | None) -> str | None:
        """Reject formulas the session check cannot evaluate."""
        if value is None:
            return None
        return _validate_balance_formula(value)

    @model_validator(mode="after")
    def _single_roi_source(self) -> "GameUpdate":
        """Reject payloads that select and create a ROI set at once."""
        if self.roi_set_id is not None and self.roi_set is not None:
            raise ValueError("Provide either roi_set_id or roi_set, not both")
        return self


class GameRead(GameBase):
    """Game returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    roi_set_id: int | None = None
    roi_set: RoiSetRead | None = None


class GameCsvImportGame(BaseModel):
    """One validated game record from an uploaded CSV."""

    name: str = Field(min_length=1, max_length=255)
    provider_name: str = Field(min_length=1, max_length=255)
    url: str = Field(min_length=1, max_length=2048)

    @field_validator("name", "provider_name")
    @classmethod
    def _nonblank_name(cls, value: str) -> str:
        """Trim imported names and reject whitespace-only values."""
        value = value.strip()
        if not value:
            raise ValueError("Game and provider names cannot be blank.")
        return value

    @field_validator("url")
    @classmethod
    def _valid_http_url(cls, value: str) -> str:
        """Only persist credential-free HTTP(S) game URLs."""
        try:
            parts = urlsplit(value)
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
        return value


class GameCsvImportRequest(BaseModel):
    """Games to persist from a CSV upload."""

    games: list[GameCsvImportGame] = Field(min_length=1, max_length=5000)


class GameCsvImportGameRead(GameRead):
    """Imported game record including its provider display name."""

    provider_name: str


class GameCsvImportResult(BaseModel):
    """Summary and persisted records from a CSV import."""

    created: int
    updated: int
    unchanged: int
    games: list[GameCsvImportGameRead]


class GamePage(BaseModel):
    """A page of games."""

    items: list[GameRead]
    total: int
    skip: int
    limit: int
