"""Balance mismatch checks for stored OCR readings.

Each active reading in a session is compared with the balance predicted by the
game's operator-defined formula. The previous reading comes from spin order, so
checks stay stable across pagination and after individual corrections.
"""

import ast
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import SpinReading
from app.services import games as game_service
from app.services.balance_formula import (
    FormulaError,
    compile_formula,
    evaluate_expression,
)

BalanceCheckStatus = Literal["match", "mismatch", "unavailable"]


@dataclass(frozen=True)
class BalanceCheckItem:
    """Result of checking one reading against the expected balance."""

    reading_id: int
    spin_number: int
    status: BalanceCheckStatus
    balance: Decimal | None
    prev_balance: Decimal | None
    expected_balance: Decimal | None
    difference: Decimal | None
    message: str | None


@dataclass(frozen=True)
class BalanceCheckResult:
    """Session totals and per-reading results for one balance check."""

    session_id: str
    formula: str
    items: list[BalanceCheckItem]

    @property
    def total_count(self) -> int:
        """Return the number of readings covered by the check."""
        return len(self.items)

    @property
    def matched_count(self) -> int:
        """Return the number of readings whose balance matched."""
        return sum(1 for item in self.items if item.status == "match")

    @property
    def mismatched_count(self) -> int:
        """Return the number of readings whose balance did not match."""
        return sum(1 for item in self.items if item.status == "mismatch")

    @property
    def unavailable_count(self) -> int:
        """Return the number of readings that could not be checked."""
        return sum(1 for item in self.items if item.status == "unavailable")


def _reading_values(
    reading: SpinReading, previous: SpinReading | None
) -> dict[str, Decimal | int | bool | None]:
    """Build the formula variable environment for one reading."""
    return {
        "balance": reading.balance,
        "prev_balance": previous.balance if previous is not None else None,
        "bet": reading.bet,
        "win": reading.win,
        "prev_bet": previous.bet if previous is not None else None,
        "prev_win": previous.win if previous is not None else None,
        "is_freespin": reading.is_freespin,
        "prev_is_freespin": (
            previous.is_freespin if previous is not None else None
        ),
        "spin_number": reading.spin_number,
        "prev_spin_number": (
            previous.spin_number if previous is not None else None
        ),
    }


def _check_reading(
    reading: SpinReading,
    previous: SpinReading | None,
    expression: ast.Expression,
) -> BalanceCheckItem:
    """Evaluate the formula for one reading and classify the result."""
    values = _reading_values(reading, previous)
    previous_balance = previous.balance if previous is not None else None
    expected: Decimal | None = None
    message: str | None = None

    try:
        expected = evaluate_expression(expression, values)
    except FormulaError as exc:
        message = str(exc)

    if reading.balance is None:
        return BalanceCheckItem(
            reading_id=reading.id,
            spin_number=reading.spin_number,
            status="unavailable",
            balance=None,
            prev_balance=previous_balance,
            expected_balance=expected,
            difference=None,
            message=message or "Balance is missing for this reading.",
        )

    if expected is None:
        return BalanceCheckItem(
            reading_id=reading.id,
            spin_number=reading.spin_number,
            status="unavailable",
            balance=reading.balance,
            prev_balance=previous_balance,
            expected_balance=None,
            difference=None,
            message=message,
        )

    difference = reading.balance - expected
    matched = difference == 0
    return BalanceCheckItem(
        reading_id=reading.id,
        spin_number=reading.spin_number,
        status="match" if matched else "mismatch",
        balance=reading.balance,
        prev_balance=previous_balance,
        expected_balance=expected,
        difference=difference,
        message=(
            None
            if matched
            else (
                f"Balance differs by {difference:+.2f} from the expected "
                f"{expected:.2f}."
            )
        ),
    )


async def check_session_balance(
    db: AsyncSession, game_id: int, session_id: str
) -> BalanceCheckResult:
    """Compare every active reading in one session with the game formula.

    The comparison is exact: the reading's balance must equal the formula
    result. OCR stores amounts with two decimals, so no rounding allowance is
    needed.

    Args:
        db: Active database session.
        game_id: Primary key of the game.
        session_id: Stored screenshot session to check.

    Returns:
        Per-reading results and summary counts. The previous reading is the
        preceding active spin, so soft-deleted rows do not shift the chain.

    Raises:
        HTTPException: If the game does not exist or its saved formula is not
            valid.
    """
    game = await game_service.get_game(db, game_id)

    try:
        expression = compile_formula(game.balance_check_formula)
    except FormulaError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Balance check formula is invalid: {exc}",
        ) from exc

    stmt = (
        select(SpinReading)
        .where(
            SpinReading.game_id == game_id,
            SpinReading.session_id == session_id,
            SpinReading.deleted_at.is_(None),
        )
        .order_by(SpinReading.spin_number.asc(), SpinReading.id.asc())
    )
    readings = list(await db.scalars(stmt))

    items: list[BalanceCheckItem] = []
    previous: SpinReading | None = None
    for reading in readings:
        items.append(_check_reading(reading, previous, expression))
        previous = reading

    return BalanceCheckResult(
        session_id=session_id,
        formula=game.balance_check_formula,
        items=items,
    )
