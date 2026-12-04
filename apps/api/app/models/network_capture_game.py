"""Game catalog dedicated to network capture."""

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class NetworkCaptureGame(Base):
    """A game imported for MITM network capture, independent of OCR games."""

    __tablename__ = "network_capture_games"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    provider_name: Mapped[str] = mapped_column(String(255))
    url: Mapped[str] = mapped_column(String(2048))
