"""Game catalog scraping request and response schemas."""

from datetime import datetime
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

CatalogScrapeStatus = Literal[
    "starting",
    "running",
    "completed",
    "failed",
    "cancelled",
]

DEFAULT_URL = "https://allspins.com/en/games/category/slots"
DEFAULT_GAMES_CONTAINER = "div#gamesList"
DEFAULT_GAME_ITEM = (
    "div.gameItemJs.group.relative.flex.h-full."
    "cursor-pointer.flex-col.gap-1"
)
DEFAULT_TITLE_SELECTOR = "p"


class GameCatalogScrapeCreate(BaseModel):
    """URL and CSS selectors for one extraction run."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(default=DEFAULT_URL, min_length=1, max_length=2048)
    games_container: str = Field(
        default=DEFAULT_GAMES_CONTAINER, min_length=1, max_length=500
    )
    game_item: str = Field(default=DEFAULT_GAME_ITEM, min_length=1, max_length=500)
    title_selector: str = Field(
        default=DEFAULT_TITLE_SELECTOR, min_length=1, max_length=500
    )
    auto_scroll: bool = True
    # Click a "Load more" button when the list stops growing.
    load_more: bool = True
    # CSS selector of that button; empty recognizes common labels instead.
    load_more_selector: str | None = Field(default=None, max_length=500)

    @field_validator("load_more_selector")
    @classmethod
    def _optional_selector(cls, value: str | None) -> str | None:
        """Treat a blank load-more selector as "detect automatically"."""
        if value is None:
            return None
        return value.strip() or None

    @field_validator("url")
    @classmethod
    def _valid_http_url(cls, value: str) -> str:
        """Accept only absolute HTTP(S) pages without embedded credentials."""
        value = value.strip()
        parsed = urlsplit(value)
        if (
            parsed.scheme.lower() not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("Enter an absolute HTTP or HTTPS URL.")
        try:
            _ = parsed.port
        except ValueError as exc:
            raise ValueError("Enter a valid HTTP or HTTPS URL.") from exc
        return value

    @field_validator("games_container", "game_item", "title_selector")
    @classmethod
    def _nonempty_selector(cls, value: str) -> str:
        """Trim selectors and reject whitespace-only input."""
        value = value.strip()
        if not value:
            raise ValueError("CSS selectors cannot be empty.")
        return value


class GameCatalogScrapeAutoScrollUpdate(BaseModel):
    """Turn automatic scrolling or "Load more" clicks on or off while running."""

    model_config = ConfigDict(extra="forbid")

    auto_scroll: bool | None = None
    load_more: bool | None = None


class GameCatalogScrapeSummary(BaseModel):
    """Progress and settings for one scrape, without its values.

    Listing up to 50 parallel runs every second would otherwise send every
    extracted value of every run; the selected run is fetched in full.
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    url: str
    games_container: str
    game_item: str
    title_selector: str
    status: CatalogScrapeStatus
    loaded_games: int
    value_count: int = 0
    error: str | None
    warning: str | None = None
    notice: str | None = None
    auto_scroll: bool = True
    load_more: bool = True
    load_more_selector: str | None = None
    desktop_available: bool = False
    window_available: bool = False
    created_at: datetime
    finished_at: datetime | None


class GameCatalogScrapeRead(GameCatalogScrapeSummary):
    """Progress, extraction settings, and values for one scrape."""

    titles: list[str]
