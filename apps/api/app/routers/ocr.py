"""OCR extraction routes for stored game screenshots."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.schemas import (
    OcrBalanceCheckItemRead,
    OcrBalanceCheckRead,
    OcrDeletedSpinReadingRead,
    OcrRunCreate,
    OcrRunRead,
    OcrSessionBetUpdate,
    OcrSessionBetUpdateResult,
    OcrSessionSummaryRead,
    OcrSpinReadingPage,
    OcrSpinReadingRead,
    OcrSpinReadingUpdate,
)
from app.services import balance_checks, ocr_extraction
from app.services import games as game_service

router = APIRouter(prefix="/games", tags=["ocr"])

DbSession = Annotated[AsyncSession, Depends(get_db)]


@router.post(
    "/{game_id}/ocr-runs",
    response_model=OcrRunRead,
    status_code=status.HTTP_201_CREATED,
)
async def start_ocr_run(
    game_id: int, payload: OcrRunCreate, db: DbSession
) -> OcrRunRead:
    """Start reading a stored screenshot session for a game.

    Args:
        game_id: Primary key of the game.
        payload: Stored screenshot session to read.
        db: Active database session.

    Returns:
        The created run, which continues in the background.

    Raises:
        HTTPException: If the game, ROI set, or screenshot session is missing,
            the session is still capturing, or OCR is already running for it.
    """
    run = await ocr_extraction.manager.start_run(
        db, game_id, payload.session_id
    )
    return OcrRunRead.model_validate(run)


@router.get(
    "/{game_id}/ocr-runs", response_model=list[OcrRunRead]
)
async def list_ocr_runs(game_id: int, db: DbSession) -> list[OcrRunRead]:
    """List OCR runs for a game, oldest first."""
    await game_service.get_game(db, game_id)
    return [
        OcrRunRead.model_validate(run)
        for run in ocr_extraction.manager.list_runs(game_id)
    ]


@router.get(
    "/{game_id}/ocr-runs/{run_id}", response_model=OcrRunRead
)
async def get_ocr_run(game_id: int, run_id: str) -> OcrRunRead:
    """Return one OCR run with its current progress."""
    run = ocr_extraction.manager.get_run(game_id, run_id)
    return OcrRunRead.model_validate(run)


@router.delete(
    "/{game_id}/ocr-runs/{run_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def stop_ocr_run(game_id: int, run_id: str) -> None:
    """Stop a running OCR extraction and keep readings already stored."""
    await ocr_extraction.manager.stop_run(game_id, run_id)


@router.get(
    "/{game_id}/ocr-readings",
    response_model=OcrSpinReadingPage,
)
async def list_ocr_readings(
    game_id: int,
    db: DbSession,
    session_id: Annotated[str | None, Query(max_length=128)] = None,
    sort: Annotated[Literal["asc", "desc"], Query()] = "desc",
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> OcrSpinReadingPage:
    """List stored OCR readings for a game.

    Args:
        game_id: Primary key of the game.
        db: Active database session.
        session_id: Optional stored session to filter by.
        sort: Order by spin number, ascending or descending.
        skip: Number of readings to skip.
        limit: Maximum number of readings to return.

    Returns:
        A page of readings in the requested spin order.
    """
    readings, total = await ocr_extraction.list_readings(
        db,
        game_id,
        session_id=session_id,
        sort=sort,
        skip=skip,
        limit=limit,
    )
    return OcrSpinReadingPage(
        items=[
            OcrSpinReadingRead.model_validate(reading)
            for reading in readings
        ],
        total=total,
        skip=skip,
        limit=limit,
    )


@router.get(
    "/{game_id}/ocr-sessions",
    response_model=list[OcrSessionSummaryRead],
)
async def list_ocr_sessions(
    game_id: int, db: DbSession
) -> list[OcrSessionSummaryRead]:
    """List reading totals for each session extracted from a game.

    Args:
        game_id: Primary key of the game.
        db: Active database session.

    Returns:
        One summary per session with stored readings, newest first.

    Raises:
        HTTPException: If the game does not exist.
    """
    summaries = await ocr_extraction.list_session_summaries(db, game_id)
    return [
        OcrSessionSummaryRead.model_validate(summary)
        for summary in summaries
    ]


@router.get(
    "/{game_id}/ocr-sessions/{session_id}/balance-check",
    response_model=OcrBalanceCheckRead,
)
async def check_ocr_session_balance(
    game_id: int, session_id: str, db: DbSession
) -> OcrBalanceCheckRead:
    """Check stored readings against the game's balance formula.

    Every active reading is compared with the exact balance predicted from
    the preceding spin and the saved formula. The complete session is
    evaluated at once so a mismatch on the first row of a page is still
    checked against the spin before it.

    Args:
        game_id: Primary key of the game.
        session_id: Stored screenshot session to check.
        db: Active database session.

    Returns:
        Per-reading outcomes and match, mismatch, and unavailable counts.

    Raises:
        HTTPException: If the game does not exist or its saved formula is
            invalid.
    """
    result = await balance_checks.check_session_balance(
        db, game_id, session_id
    )
    return OcrBalanceCheckRead(
        session_id=result.session_id,
        formula=result.formula,
        total_count=result.total_count,
        matched_count=result.matched_count,
        mismatched_count=result.mismatched_count,
        unavailable_count=result.unavailable_count,
        items=[
            OcrBalanceCheckItemRead(
                reading_id=item.reading_id,
                spin_number=item.spin_number,
                status=item.status,
                balance=(
                    float(item.balance)
                    if item.balance is not None
                    else None
                ),
                prev_balance=(
                    float(item.prev_balance)
                    if item.prev_balance is not None
                    else None
                ),
                expected_balance=(
                    float(item.expected_balance)
                    if item.expected_balance is not None
                    else None
                ),
                difference=(
                    float(item.difference)
                    if item.difference is not None
                    else None
                ),
                message=item.message,
            )
            for item in result.items
        ],
    )


@router.patch(
    "/{game_id}/ocr-readings/{reading_id}",
    response_model=OcrSpinReadingRead,
)
async def update_ocr_reading(
    game_id: int,
    reading_id: int,
    payload: OcrSpinReadingUpdate,
    db: DbSession,
) -> OcrSpinReadingRead:
    """Correct one extracted reading.

    Args:
        game_id: Primary key of the game that owns the reading.
        reading_id: Primary key of the reading to update.
        payload: Balance, bet, win, or free-spin corrections.
        db: Active database session.

    Returns:
        The updated reading.

    Raises:
        HTTPException: If the game or reading does not exist, or an OCR run is
            still writing readings for the session.
    """
    reading = await ocr_extraction.update_reading(
        db, game_id, reading_id, payload
    )
    return OcrSpinReadingRead.model_validate(reading)


@router.patch(
    "/{game_id}/ocr-readings/{session_id}/bet",
    response_model=OcrSessionBetUpdateResult,
)
async def update_ocr_session_bet(
    game_id: int,
    session_id: str,
    payload: OcrSessionBetUpdate,
    db: DbSession,
) -> OcrSessionBetUpdateResult:
    """Set the bet on every active reading in one session.

    Args:
        game_id: Primary key of the game that owns the readings.
        session_id: Stored screenshot session to update.
        payload: Bet amount to store on each reading.
        db: Active database session.

    Returns:
        How many active readings were updated.

    Raises:
        HTTPException: If the game does not exist or an OCR run is still
            writing readings for the session.
    """
    updated_count = await ocr_extraction.update_session_bet(
        db, game_id, session_id, payload.bet
    )
    return OcrSessionBetUpdateResult(updated_count=updated_count)


@router.delete(
    "/{game_id}/ocr-readings/{session_id}/{reading_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_ocr_reading(
    game_id: int,
    session_id: str,
    reading_id: int,
    db: DbSession,
) -> None:
    """Soft-delete one extracted reading from a stored session.

    The reading is kept so it can be restored from the undo list.

    Args:
        game_id: Primary key of the game that owns the reading.
        session_id: Session the reading belongs to.
        reading_id: Primary key of the reading to delete.
        db: Active database session.

    Raises:
        HTTPException: If the game or reading does not exist, or an OCR run is
            still writing readings for the session.
    """
    await ocr_extraction.delete_reading(db, game_id, session_id, reading_id)


@router.get(
    "/{game_id}/ocr-readings/{session_id}/deleted",
    response_model=list[OcrDeletedSpinReadingRead],
)
async def list_deleted_ocr_readings(
    game_id: int,
    session_id: str,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> list[OcrDeletedSpinReadingRead]:
    """List recently deleted readings for one session.

    Args:
        game_id: Primary key of the game.
        session_id: Session whose deleted readings are listed.
        db: Active database session.
        limit: Maximum number of deleted readings to return.

    Returns:
        Deleted readings, most recently deleted first.

    Raises:
        HTTPException: If the game does not exist.
    """
    readings = await ocr_extraction.list_deleted_readings(
        db, game_id, session_id, limit=limit
    )
    return [
        OcrDeletedSpinReadingRead.model_validate(reading)
        for reading in readings
    ]


@router.post(
    "/{game_id}/ocr-readings/{session_id}/{reading_id}/restore",
    response_model=OcrSpinReadingRead,
)
async def restore_ocr_reading(
    game_id: int,
    session_id: str,
    reading_id: int,
    db: DbSession,
) -> OcrSpinReadingRead:
    """Restore one soft-deleted reading.

    Args:
        game_id: Primary key of the game that owns the reading.
        session_id: Session the reading belongs to.
        reading_id: Primary key of the reading to restore.
        db: Active database session.

    Returns:
        The restored reading.

    Raises:
        HTTPException: If the game or deleted reading does not exist, or an
            OCR run is still writing readings for the session.
    """
    reading = await ocr_extraction.restore_reading(
        db, game_id, session_id, reading_id
    )
    return OcrSpinReadingRead.model_validate(reading)


@router.delete(
    "/{game_id}/ocr-readings/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_ocr_session_readings(
    game_id: int, session_id: str, db: DbSession
) -> None:
    """Delete all OCR readings extracted from one stored session.

    Args:
        game_id: Primary key of the game.
        session_id: Stored screenshot session to clear.
        db: Active database session.

    Raises:
        HTTPException: If the game is missing or an OCR run is still writing
            readings for the session.
    """
    await ocr_extraction.delete_readings(
        db, game_id, session_id=session_id
    )


@router.delete(
    "/{game_id}/ocr-readings",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_all_ocr_readings(game_id: int, db: DbSession) -> None:
    """Delete every OCR reading stored for a game.

    Args:
        game_id: Primary key of the game.
        db: Active database session.

    Raises:
        HTTPException: If the game is missing or an OCR run is still writing
            readings for the game.
    """
    await ocr_extraction.delete_readings(db, game_id)
