"""Business logic for games."""

from fastapi import HTTPException, status
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Load, selectinload

from app.models import Game, GameProvider, RoiSet, SpinReading
from app.schemas import GameCreate, GameCsvImportGame, GameUpdate, RoiSetCreate
from app.services import roi_sets as roi_set_service
from app.services.balance_formula import DEFAULT_BALANCE_FORMULA


async def _ensure_game_provider(db: AsyncSession, provider_id: int) -> None:
    """Validate that a game provider exists.

    Args:
        db: Active database session.
        provider_id: Primary key of the game provider.

    Raises:
        HTTPException: If the game provider does not exist.
    """
    if await db.get(GameProvider, provider_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game provider not found",
        )


async def _resolve_roi_set(
    db: AsyncSession,
    provider_id: int,
    roi_set_id: int | None,
    roi_set_data: RoiSetCreate | None,
) -> RoiSet | None:
    """Select an existing ROI set or create a new one for a provider.

    Args:
        db: Active database session.
        provider_id: Provider that owns the ROI set.
        roi_set_id: Existing ROI set selected by the user.
        roi_set_data: New ROI set to create and attach to the provider.

    Returns:
        The referenced or newly added ROI set, or ``None`` when the game does
        not use one.

    Raises:
        HTTPException: If the selected set does not belong to the provider.
    """
    if roi_set_data is not None:
        return await roi_set_service.add_roi_set(
            db, provider_id, roi_set_data
        )
    if roi_set_id is not None:
        return await roi_set_service.get_roi_set_for_provider(
            db, provider_id, roi_set_id
        )
    return None


def _game_options() -> tuple[Load, ...]:
    """Return eager-load options for a game's ROI set and its ROIs."""
    return (
        selectinload(Game.roi_set).selectinload(RoiSet.rois),
    )


async def create_game(db: AsyncSession, data: GameCreate) -> Game:
    """Create and persist a game.

    Args:
        db: Active database session.
        data: Validated game creation payload.

    Returns:
        The persisted game.

    Raises:
        HTTPException: If the referenced game provider does not exist.
    """
    await _ensure_game_provider(db, data.game_provider_id)
    roi_set = await _resolve_roi_set(
        db, data.game_provider_id, data.roi_set_id, data.roi_set
    )

    game = Game(
        name=data.name,
        number_of_spins=data.number_of_spins,
        spin_wait_seconds=data.spin_wait_seconds,
        url=data.url,
        game_provider_id=data.game_provider_id,
        roi_set=roi_set,
        balance_check_formula=data.balance_check_formula,
    )
    db.add(game)
    await db.commit()
    return await get_game(db, game.id)


async def import_games_csv(
    db: AsyncSession,
    games: list[GameCsvImportGame],
) -> tuple[list[tuple[Game, str]], int, int, int]:
    """Persist CSV games, updating only URLs for matching provider/name pairs.

    Duplicate pairs within one upload use the URL from their last CSV row.
    """
    unique_games: list[GameCsvImportGame] = []
    row_by_key: dict[tuple[str, str], int] = {}
    for imported_game in games:
        key = (
            imported_game.provider_name.casefold(),
            imported_game.name.casefold(),
        )
        row_index = row_by_key.get(key)
        if row_index is None:
            row_by_key[key] = len(unique_games)
            unique_games.append(imported_game)
        else:
            unique_games[row_index] = unique_games[row_index].model_copy(
                update={"url": imported_game.url}
            )

    providers = list(await db.scalars(select(GameProvider).order_by(GameProvider.id)))
    providers_by_name: dict[str, GameProvider] = {}
    for provider in providers:
        providers_by_name.setdefault(provider.name.casefold(), provider)

    new_providers: dict[str, GameProvider] = {}
    for imported_game in unique_games:
        provider_key = imported_game.provider_name.casefold()
        if provider_key not in providers_by_name and provider_key not in new_providers:
            new_providers[provider_key] = GameProvider(name=imported_game.provider_name)
    if new_providers:
        db.add_all(new_providers.values())
        await db.flush()
        providers_by_name.update(new_providers)

    existing_games = list(await db.scalars(select(Game).order_by(Game.id)))
    games_by_key: dict[tuple[int, str], Game] = {}
    for game in existing_games:
        games_by_key.setdefault((game.game_provider_id, game.name.casefold()), game)

    affected_games: list[tuple[Game, str]] = []
    created = 0
    updated = 0
    unchanged = 0
    for imported_game in unique_games:
        provider = providers_by_name[imported_game.provider_name.casefold()]
        key = (provider.id, imported_game.name.casefold())
        game = games_by_key.get(key)
        if game is None:
            game = Game(
                name=imported_game.name,
                number_of_spins=1000,
                spin_wait_seconds=12,
                url=imported_game.url,
                game_provider_id=provider.id,
                balance_check_formula=DEFAULT_BALANCE_FORMULA,
            )
            db.add(game)
            games_by_key[key] = game
            created += 1
        elif game.url != imported_game.url:
            game.url = imported_game.url
            updated += 1
        else:
            unchanged += 1
        affected_games.append((game, provider.name))

    await db.commit()
    game_ids = [game.id for game, _ in affected_games]
    stmt = select(Game).where(Game.id.in_(game_ids)).options(*_game_options())
    persisted_games = {game.id: game for game in await db.scalars(stmt)}
    return (
        [
            (persisted_games[game.id], provider_name)
            for game, provider_name in affected_games
        ],
        created,
        updated,
        unchanged,
    )


async def list_games(
    db: AsyncSession,
    *,
    name: str | None = None,
    skip: int = 0,
    limit: int = 20,
) -> tuple[list[Game], int]:
    """Return a page of games, optionally filtered by name.

    Args:
        db: Active database session.
        name: Case-insensitive substring to match against game names.
        skip: Number of games to skip.
        limit: Maximum number of games to return.

    Returns:
        A tuple of the games on the requested page and the total count.
    """
    filters = []
    if name:
        filters.append(Game.name.ilike(f"%{name}%"))

    count_stmt = select(func.count()).select_from(Game).where(*filters)
    total = await db.scalar(count_stmt) or 0

    stmt = (
        select(Game)
        .where(*filters)
        .options(*_game_options())
        .order_by(Game.id)
        .offset(skip)
        .limit(limit)
    )
    games = list(await db.scalars(stmt))
    return games, total


async def get_game(db: AsyncSession, game_id: int) -> Game:
    """Return a game by ID.

    Args:
        db: Active database session.
        game_id: Primary key of the game.

    Returns:
        The matching game.

    Raises:
        HTTPException: If the game does not exist.
    """
    stmt = (
        select(Game)
        .where(Game.id == game_id)
        .options(*_game_options())
    )
    game = await db.scalar(stmt)
    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found",
        )
    return game


async def get_game_by_name(db: AsyncSession, name: str) -> Game:
    """Return a game by case-insensitive name.

    Args:
        db: Active database session.
        name: Name of the game to find.

    Returns:
        The first matching game.

    Raises:
        HTTPException: If no game matches the name.
    """
    stmt = (
        select(Game)
        .where(func.lower(Game.name) == name.lower())
        .options(*_game_options())
        .order_by(Game.id)
        .limit(1)
    )
    game = await db.scalar(stmt)
    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found",
        )
    return game


async def update_game(
    db: AsyncSession, game_id: int, data: GameUpdate
) -> Game:
    """Update a game and persist the changes.

    A selected or newly created ROI set must belong to the game's provider.
    Changing the provider without choosing a ROI set clears the existing
    association because sets are scoped to a single provider.

    Args:
        db: Active database session.
        game_id: Primary key of the game.
        data: Fields to update. Omitted or null fields are left unchanged.

    Returns:
        The updated game.

    Raises:
        HTTPException: If the game, the referenced game provider, or the
            selected ROI set does not exist or belongs to another provider.
    """
    game = await get_game(db, game_id)
    updates = data.model_dump(exclude_unset=True, exclude_none=True)

    provider_id = updates.get("game_provider_id", game.game_provider_id)
    provider_changed = provider_id != game.game_provider_id
    if provider_changed:
        await _ensure_game_provider(db, provider_id)

    if data.roi_set is not None:
        game.roi_set = await roi_set_service.add_roi_set(
            db, provider_id, data.roi_set
        )
    elif "roi_set_id" in data.model_fields_set:
        if data.roi_set_id is None:
            game.roi_set = None
        else:
            game.roi_set = await roi_set_service.get_roi_set_for_provider(
                db, provider_id, data.roi_set_id
            )
    elif provider_changed:
        game.roi_set = None

    for field, value in updates.items():
        if field in {"roi_set", "roi_set_id"}:
            continue
        setattr(game, field, value)

    await db.commit()
    return await get_game(db, game_id)


async def delete_game(db: AsyncSession, game_id: int) -> None:
    """Delete a game.

    Args:
        db: Active database session.
        game_id: Primary key of the game.

    Raises:
        HTTPException: If the game does not exist.
    """
    game = await get_game(db, game_id)
    await db.execute(delete(SpinReading).where(SpinReading.game_id == game_id))
    await db.delete(game)
    await db.commit()
