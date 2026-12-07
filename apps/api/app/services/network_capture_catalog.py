"""Business logic for the isolated network capture game catalog."""

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import NetworkCaptureGame
from app.schemas.network_capture_catalog import NetworkCaptureCatalogGameCsvRow


async def list_games(db: AsyncSession) -> list[NetworkCaptureGame]:
    """List network capture games by provider and name."""
    return list(
        await db.scalars(
            select(NetworkCaptureGame).order_by(
                func.lower(NetworkCaptureGame.provider_name),
                func.lower(NetworkCaptureGame.name),
                NetworkCaptureGame.id,
            )
        )
    )


async def import_games(
    db: AsyncSession,
    imported_games: list[NetworkCaptureCatalogGameCsvRow],
) -> tuple[list[NetworkCaptureGame], int, int, int]:
    """Upsert games by case-insensitive provider/name without touching OCR data."""
    unique_games: dict[tuple[str, str], NetworkCaptureCatalogGameCsvRow] = {}
    for imported_game in imported_games:
        key = (
            imported_game.provider_name.casefold(),
            imported_game.name.casefold(),
        )
        unique_games[key] = imported_game

    existing_games = list(await db.scalars(select(NetworkCaptureGame)))
    games_by_key: dict[tuple[str, str], NetworkCaptureGame] = {}
    for game in existing_games:
        games_by_key.setdefault(
            (game.provider_name.casefold(), game.name.casefold()), game
        )

    affected_games: list[NetworkCaptureGame] = []
    created = 0
    updated = 0
    unchanged = 0
    for key, imported_game in unique_games.items():
        game = games_by_key.get(key)
        if game is None:
            game = NetworkCaptureGame(
                name=imported_game.name,
                provider_name=imported_game.provider_name,
                url=imported_game.url,
            )
            db.add(game)
            games_by_key[key] = game
            created += 1
        elif game.url != imported_game.url:
            game.url = imported_game.url
            updated += 1
        else:
            unchanged += 1
        affected_games.append(game)

    await db.commit()
    return affected_games, created, updated, unchanged


async def update_game_url(
    db: AsyncSession, game_id: int, url: str
) -> NetworkCaptureGame:
    """Update a network capture game's URL."""
    game = await db.get(NetworkCaptureGame, game_id)
    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Network capture game not found",
        )
    game.url = url
    await db.commit()
    return game


async def delete_game(db: AsyncSession, game_id: int) -> None:
    """Delete a network capture game without affecting OCR games."""
    game = await db.get(NetworkCaptureGame, game_id)
    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Network capture game not found",
        )
    await db.delete(game)
    await db.commit()
