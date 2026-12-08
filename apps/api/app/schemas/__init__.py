"""Pydantic request and response schemas."""

from app.schemas.capture_config import CaptureConfigRead
from app.schemas.game import (
    GameBase,
    GameCreate,
    GameCsvImportGame,
    GameCsvImportGameRead,
    GameCsvImportRequest,
    GameCsvImportResult,
    GamePage,
    GameRead,
    GameUpdate,
)
from app.schemas.game_catalog import (
    GameCatalogScrapeCreate,
    GameCatalogScrapeRead,
)
from app.schemas.game_provider import (
    GameProviderBase,
    GameProviderCreate,
    GameProviderPage,
    GameProviderRead,
    GameProviderUpdate,
)
from app.schemas.network_capture import (
    NetworkCaptureLogsDelete,
    NetworkCaptureSessionCreate,
    NetworkCaptureSessionRead,
    NetworkCaptureSessionsDelete,
)
from app.schemas.network_capture_catalog import (
    NetworkCaptureCatalogGameCsvRow,
    NetworkCaptureCatalogGameImportRequest,
    NetworkCaptureCatalogGameImportResult,
    NetworkCaptureCatalogGameRead,
    NetworkCaptureCatalogGameUrlUpdate,
)
from app.schemas.ocr import (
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
from app.schemas.roi import (
    RoiBase,
    RoiCreate,
    RoiRead,
    RoiSetCreate,
    RoiSetRead,
    RoiSetUpdate,
)
from app.schemas.roi_capture import (
    RoiCaptureSessionCreate,
    RoiCaptureSessionRead,
)
from app.schemas.screenshot_capture import (
    ScreenshotCaptureInput,
    ScreenshotCaptureSessionCreate,
    ScreenshotCaptureSessionRead,
    StoredScreenshotSessionRead,
)

__all__ = [
    "CaptureConfigRead",
    "GameBase",
    "GameCatalogScrapeCreate",
    "GameCatalogScrapeRead",
    "GameCreate",
    "GameCsvImportGame",
    "GameCsvImportGameRead",
    "GameCsvImportRequest",
    "GameCsvImportResult",
    "GamePage",
    "GameProviderBase",
    "GameProviderCreate",
    "GameProviderPage",
    "GameProviderRead",
    "GameProviderUpdate",
    "GameRead",
    "GameUpdate",
    "NetworkCaptureCatalogGameCsvRow",
    "NetworkCaptureCatalogGameImportRequest",
    "NetworkCaptureCatalogGameImportResult",
    "NetworkCaptureCatalogGameRead",
    "NetworkCaptureCatalogGameUrlUpdate",
    "NetworkCaptureLogsDelete",
    "NetworkCaptureSessionCreate",
    "NetworkCaptureSessionRead",
    "NetworkCaptureSessionsDelete",
    "OcrBalanceCheckItemRead",
    "OcrBalanceCheckRead",
    "OcrDeletedSpinReadingRead",
    "OcrRunCreate",
    "OcrRunRead",
    "OcrSessionBetUpdate",
    "OcrSessionBetUpdateResult",
    "OcrSessionSummaryRead",
    "OcrSpinReadingPage",
    "OcrSpinReadingRead",
    "OcrSpinReadingUpdate",
    "RoiBase",
    "RoiCaptureSessionCreate",
    "RoiCaptureSessionRead",
    "RoiCreate",
    "RoiRead",
    "RoiSetCreate",
    "RoiSetRead",
    "RoiSetUpdate",
    "ScreenshotCaptureInput",
    "ScreenshotCaptureSessionCreate",
    "ScreenshotCaptureSessionRead",
    "StoredScreenshotSessionRead",
]
