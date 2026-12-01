"""Game catalog scraping routes."""

from fastapi import APIRouter, Response, status

from app.schemas import GameCatalogScrapeCreate, GameCatalogScrapeRead
from app.services.game_catalog import manager

router = APIRouter(prefix="/game-catalog", tags=["game-catalog"])


@router.post(
    "/scrapes",
    response_model=GameCatalogScrapeRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_game_catalog_scrape(
    payload: GameCatalogScrapeCreate | None = None,
) -> GameCatalogScrapeRead:
    """Start an extraction in the API server's configured browser."""
    config = payload or GameCatalogScrapeCreate()
    return GameCatalogScrapeRead.model_validate(
        manager.start(
            url=config.url,
            games_container=config.games_container,
            game_item=config.game_item,
            title_selector=config.title_selector,
        )
    )


@router.get(
    "/scrapes/{session_id}",
    response_model=GameCatalogScrapeRead,
)
async def get_game_catalog_scrape(
    session_id: str,
) -> GameCatalogScrapeRead:
    """Return the latest progress or results for one scrape."""
    return GameCatalogScrapeRead.model_validate(manager.get(session_id))


@router.delete(
    "/scrapes/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def stop_game_catalog_scrape(session_id: str) -> Response:
    """Stop one scrape and close its server-side browser."""
    await manager.stop(session_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
