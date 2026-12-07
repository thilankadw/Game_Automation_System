"""Routes for the isolated network capture game catalog."""

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.schemas.network_capture_catalog import (
    NetworkCaptureCatalogGameImportRequest,
    NetworkCaptureCatalogGameImportResult,
    NetworkCaptureCatalogGameRead,
    NetworkCaptureCatalogGameUrlUpdate,
)
from app.services import network_capture_catalog as catalog_service

router = APIRouter(
    prefix="/network-capture/games", tags=["network-capture"]
)

DbSession = Annotated[AsyncSession, Depends(get_db)]


@router.get("", response_model=list[NetworkCaptureCatalogGameRead])
async def list_network_capture_games(
    db: DbSession,
) -> list[NetworkCaptureCatalogGameRead]:
    """List games imported specifically for network capture."""
    return [
        NetworkCaptureCatalogGameRead.model_validate(game)
        for game in await catalog_service.list_games(db)
    ]


@router.post(
    "/import-csv",
    response_model=NetworkCaptureCatalogGameImportResult,
)
async def import_network_capture_games(
    payload: NetworkCaptureCatalogGameImportRequest,
    db: DbSession,
) -> NetworkCaptureCatalogGameImportResult:
    """Import CSV rows into the network capture catalog only."""
    games, created, updated, unchanged = await catalog_service.import_games(
        db, payload.games
    )
    return NetworkCaptureCatalogGameImportResult(
        created=created,
        updated=updated,
        unchanged=unchanged,
        games=[
            NetworkCaptureCatalogGameRead.model_validate(game)
            for game in games
        ],
    )


@router.patch(
    "/{game_id}",
    response_model=NetworkCaptureCatalogGameRead,
)
async def update_network_capture_game(
    game_id: int,
    payload: NetworkCaptureCatalogGameUrlUpdate,
    db: DbSession,
) -> NetworkCaptureCatalogGameRead:
    """Update a network capture catalog game's URL."""
    game = await catalog_service.update_game_url(db, game_id, payload.url)
    return NetworkCaptureCatalogGameRead.model_validate(game)


@router.delete(
    "/{game_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_network_capture_game(
    game_id: int, db: DbSession
) -> Response:
    """Delete a network capture catalog game."""
    await catalog_service.delete_game(db, game_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
