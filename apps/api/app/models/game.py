"""Game ORM model."""

from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.game_provider import GameProvider
from app.services.balance_formula import DEFAULT_BALANCE_FORMULA

if TYPE_CHECKING:
    from app.models.roi import RoiSet


class Game(Base):
    """A game offered by a single game provider."""

    __tablename__ = "games"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    number_of_spins: Mapped[int] = mapped_column(
        default=1000, server_default="1000"
    )
    spin_wait_seconds: Mapped[int] = mapped_column(
        default=12, server_default="12"
    )
    url: Mapped[str] = mapped_column(String(2048))
    game_provider_id: Mapped[int] = mapped_column(
        ForeignKey("game_providers.id")
    )
    roi_set_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "roi_sets.id",
            ondelete="SET NULL",
            name="fk_games_roi_set_id_roi_sets",
        ),
        nullable=True,
    )
    # The formula may use prev_balance, prev_win, bet, win, and free-spin
    # flags; see app.services.balance_formula for the accepted syntax.
    balance_check_formula: Mapped[str] = mapped_column(
        String(512),
        default=DEFAULT_BALANCE_FORMULA,
        server_default=DEFAULT_BALANCE_FORMULA,
    )

    game_provider: Mapped[GameProvider] = relationship()
    roi_set: Mapped["RoiSet | None"] = relationship(lazy="selectin")

