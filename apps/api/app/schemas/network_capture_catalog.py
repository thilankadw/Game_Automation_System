"""Schemas for the isolated network capture game catalog."""

from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _validate_url(value: str) -> str:
    """Require a credential-free HTTP(S) URL."""
    value = value.strip()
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


class NetworkCaptureCatalogGameCsvRow(BaseModel):
    """One validated game from a network capture CSV."""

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
    def _valid_url(cls, value: str) -> str:
        return _validate_url(value)


class NetworkCaptureCatalogGameImportRequest(BaseModel):
    """Games to persist in the network capture catalog."""

    games: list[NetworkCaptureCatalogGameCsvRow] = Field(
        min_length=1, max_length=5000
    )


class NetworkCaptureCatalogGameRead(BaseModel):
    """A game in the isolated network capture catalog."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    provider_name: str
    url: str


class NetworkCaptureCatalogGameImportResult(BaseModel):
    """Summary and records resulting from a network capture CSV import."""

    created: int
    updated: int
    unchanged: int
    games: list[NetworkCaptureCatalogGameRead]


class NetworkCaptureCatalogGameUrlUpdate(BaseModel):
    """A replacement URL for one network capture catalog game."""

    url: str = Field(min_length=1, max_length=2048)

    @field_validator("url")
    @classmethod
    def _valid_url(cls, value: str) -> str:
        return _validate_url(value)
