"""Tests for the live ROI capture session endpoints."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from app.services import roi_capture as roi_capture_service

URL = "/roi-capture/sessions"


def test_start_roi_capture_rejects_unknown_game(client: TestClient) -> None:
    """Starting a capture for a missing game returns 404 before launching."""
    response = client.post(URL, json={"game_id": 9999})

    assert response.status_code == 404
    assert response.json()["detail"] == "Game not found"


def test_start_roi_capture_validates_payload(client: TestClient) -> None:
    """A game ID is required and must be positive."""
    assert client.post(URL, json={}).status_code == 422
    assert client.post(URL, json={"game_id": 0}).status_code == 422


def test_session_endpoints_return_404_for_unknown_id(
    client: TestClient,
) -> None:
    """Reading or stopping an unknown session returns 404."""
    assert client.get(f"{URL}/does-not-exist").status_code == 404
    assert client.delete(f"{URL}/does-not-exist").status_code == 404


def test_list_sessions_is_empty_without_a_browser(
    client: TestClient,
) -> None:
    """No capture sessions exist until a game opens a Chrome window."""
    response = client.get(URL)

    assert response.status_code == 200
    assert response.json() == []


def test_start_roi_capture_rejects_headless_host(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A headless host gets guidance instead of a failed Chrome launch."""
    monkeypatch.setenv("BROWSER_HEADLESS", "true")
    provider = client.post("/game-providers", json={"name": "Steam"}).json()
    game = client.post(
        "/games",
        json={
            "name": "Starburst",
            "url": "https://example.com/starburst",
            "game_provider_id": provider["id"],
        },
    ).json()

    response = client.post(URL, json={"game_id": game["id"]})

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert "headless" in detail
    assert "Draw ROIs" in detail


def test_concurrent_start_reuses_live_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent starts focus one session instead of opening duplicate tabs."""
    game = SimpleNamespace(
        id=1,
        name="Starburst",
        game_provider_id=1,
        url="https://example.com/starburst",
        roi_set_id=None,
    )
    page = SimpleNamespace(
        is_closed=Mock(return_value=False),
        expose_binding=AsyncMock(),
        add_init_script=AsyncMock(),
        goto=AsyncMock(),
        evaluate=AsyncMock(),
        bring_to_front=AsyncMock(),
    )
    context = SimpleNamespace(
        new_page=AsyncMock(return_value=page),
        close=AsyncMock(),
    )
    browser = SimpleNamespace(new_context=AsyncMock(return_value=context))
    manager = roi_capture_service.RoiCaptureManager()

    async def get_game(_db: object, _game_id: int) -> SimpleNamespace:
        return game

    async def ensure_browser() -> SimpleNamespace:
        return browser

    monkeypatch.setattr(roi_capture_service.game_service, "get_game", get_game)
    monkeypatch.setattr(manager, "_ensure_browser", ensure_browser)

    async def start_twice() -> None:
        first, second = await asyncio.gather(
            manager.start_session(None, game.id),
            manager.start_session(None, game.id),
        )

        assert first[0] is second[0]
        assert sorted((first[1], second[1])) == [False, True]
        assert browser.new_context.await_count == 1
        assert page.bring_to_front.await_count == 2
        await manager.stop_session(first[0].id)

    asyncio.run(start_twice())
