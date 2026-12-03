"""Tests for the automated screenshot capture session endpoints."""

import os
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from app.services import screenshot_capture
from app.services.screenshot_capture import _safe_segment

URL = "/screenshot-capture/sessions"


def _create_provider(client: TestClient, name: str = "Steam") -> int:
    """Create a game provider and return its ID."""
    response = client.post("/game-providers", json={"name": name})
    assert response.status_code == 201
    return response.json()["id"]


def _create_game(
    client: TestClient, provider_id: int, **overrides: object
) -> dict[str, object]:
    """Create a game for the provider and return its response body."""
    payload: dict[str, object] = {
        "name": "Starburst",
        "url": "https://example.com/starburst",
        "game_provider_id": provider_id,
    }
    payload.update(overrides)
    response = client.post("/games", json=payload)
    assert response.status_code == 201
    return response.json()


def _create_roi_set(
    client: TestClient,
    provider_id: int,
    names: tuple[str, ...] = ("spin_button", "balance", "bet", "win"),
) -> dict[str, object]:
    """Create a ROI set with the requested regions."""
    payload = {
        "name": "Option 1",
        "rois": [
            {"name": name, "x": 10, "y": 20, "width": 100, "height": 30}
            for name in names
        ],
    }
    response = client.post(
        f"/game-providers/{provider_id}/roi-sets", json=payload
    )
    assert response.status_code == 201
    return response.json()


def test_start_rejects_unknown_game(client: TestClient) -> None:
    """Starting a capture for a missing game returns 404."""
    response = client.post(URL, json={"game_id": 9999})

    assert response.status_code == 404
    assert response.json()["detail"] == "Game not found"


def test_client_capture_endpoints_are_not_available(
    client: TestClient,
) -> None:
    """Only server-side capture sessions can create screenshot frames."""
    assert (
        client.post("/games/1/screenshot-sessions").status_code == 404
    )
    assert (
        client.post(
            "/games/1/screenshot-sessions/0123456789abcdef0123456789abcdef/frames",
            json={"index": 1, "image_base64": "unused"},
        ).status_code
        == 404
    )


def test_make_session_dir_reports_permission_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A read-only data directory produces an actionable error message."""

    def deny(*_args: object, **_kwargs: object) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "mkdir", deny)

    with pytest.raises(HTTPException) as excinfo:
        screenshot_capture._make_session_dir(tmp_path / "session")

    assert excinfo.value.status_code == 500
    assert "cannot write" in excinfo.value.detail


def test_start_validates_payload(client: TestClient) -> None:
    """A game ID is required and must be positive."""
    assert client.post(URL, json={}).status_code == 422
    assert client.post(URL, json={"game_id": 0}).status_code == 422


def test_start_requires_an_assigned_roi_set(client: TestClient) -> None:
    """A game without a ROI set cannot start a capture."""
    provider_id = _create_provider(client)
    game = _create_game(client, provider_id)

    response = client.post(URL, json={"game_id": game["id"]})

    assert response.status_code == 422
    assert "Assign a ROI set" in response.json()["detail"]


def test_start_requires_the_spin_button_region(client: TestClient) -> None:
    """The ROI set must include the spin button region."""
    provider_id = _create_provider(client)
    roi_set = _create_roi_set(
        client, provider_id, names=("balance", "bet", "win")
    )
    game = _create_game(client, provider_id, roi_set_id=roi_set["id"])

    response = client.post(URL, json={"game_id": game["id"]})

    assert response.status_code == 422
    assert "spin_button" in response.json()["detail"]


def test_start_reuses_an_active_capture_session(client: TestClient) -> None:
    """Starting capture again returns the existing live session."""
    provider_id = _create_provider(client)
    game = _create_game(client, provider_id)
    existing = screenshot_capture.ScreenshotCaptureSession(
        id="active-capture",
        game_id=game["id"],
        game_name=game["name"],
        url=game["url"],
        roi_set_id=0,
        roi_set_name="Option 1",
        total_spins=10,
        spin_wait_seconds=1,
        output_path="/screenshots/active-capture",
        status="running",
    )
    screenshot_capture.manager._sessions[existing.id] = existing

    try:
        response = client.post(URL, json={"game_id": game["id"]})

        assert response.status_code == 201
        assert response.json()["id"] == existing.id
        assert response.json()["reused"] is True
        assert len(
            [
                session
                for session in screenshot_capture.manager._sessions.values()
                if session.game_id == game["id"]
                and not session.preview_only
                and session.status in {"starting", "running"}
            ]
        ) == 1
    finally:
        screenshot_capture.manager._sessions.pop(existing.id, None)


def test_preview_only_starts_without_an_roi_set_or_folder(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The ROI editor can open a game that has no ROI set yet.

    Preview sessions must not create an empty capture folder, because that
    would show up in the screenshot gallery as a broken session.
    """
    monkeypatch.setattr(screenshot_capture, "SCREENSHOT_DIR", tmp_path)

    async def finish_preview(
        session: screenshot_capture.ScreenshotCaptureSession,
    ) -> None:
        session.status = "cancelled"

    monkeypatch.setattr(
        screenshot_capture.manager, "_run_preview", finish_preview
    )
    provider_id = _create_provider(client)
    game = _create_game(client, provider_id)

    response = client.post(
        URL, json={"game_id": game["id"], "preview_only": True}
    )

    assert response.status_code == 201
    body = response.json()
    assert body["preview_only"] is True
    assert body["roi_set_id"] == 0
    assert body["roi_set_name"] == ""
    assert body["total_spins"] == 0
    assert list(tmp_path.rglob("*")) == []
    screenshot_capture.manager._sessions.pop(body["id"], None)


def test_preview_only_does_not_conflict_with_a_running_capture(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A preview may open while a spin capture is running for the same game."""
    monkeypatch.setattr(screenshot_capture, "SCREENSHOT_DIR", tmp_path)

    async def finish_preview(
        session: screenshot_capture.ScreenshotCaptureSession,
    ) -> None:
        session.status = "cancelled"

    monkeypatch.setattr(
        screenshot_capture.manager, "_run_preview", finish_preview
    )
    provider_id = _create_provider(client)
    game = _create_game(client, provider_id)
    running = screenshot_capture.ScreenshotCaptureSession(
        id="running-capture",
        game_id=game["id"],
        game_name=game["name"],
        url=game["url"],
        roi_set_id=0,
        roi_set_name="",
        total_spins=1,
        spin_wait_seconds=1,
        output_path="/screenshots/running-capture",
        status="running",
    )
    screenshot_capture.manager._sessions[running.id] = running

    try:
        response = client.post(
            URL, json={"game_id": game["id"], "preview_only": True}
        )

        assert response.status_code == 201
        screenshot_capture.manager._sessions.pop(response.json()["id"], None)
    finally:
        screenshot_capture.manager._sessions.pop(running.id, None)


def test_session_endpoints_return_404_for_unknown_id(
    client: TestClient,
) -> None:
    """Reading or stopping an unknown session returns 404."""
    assert client.get(f"{URL}/does-not-exist").status_code == 404
    assert client.delete(f"{URL}/does-not-exist").status_code == 404


def test_list_sessions_is_empty_without_a_run(client: TestClient) -> None:
    """No screenshot sessions exist until a capture starts."""
    response = client.get(URL)

    assert response.status_code == 200
    assert response.json() == []


def test_capture_session_exposes_live_preview(client: TestClient) -> None:
    """A session serves its latest live browser frame when one is available."""
    provider_id = _create_provider(client)
    roi_set = _create_roi_set(client, provider_id)
    game = _create_game(
        client,
        provider_id,
        roi_set_id=roi_set["id"],
        number_of_spins=0,
    )
    started = client.post(URL, json={"game_id": game["id"]})
    assert started.status_code == 201
    session_id = started.json()["id"]
    assert started.json()["preview_available"] is False

    preview_url = f"{URL}/{session_id}/preview"
    assert client.get(preview_url).status_code == 204

    screenshot_capture.manager.get_session(session_id).preview_image = b"jpeg"
    preview = client.get(preview_url)
    assert preview.status_code == 200
    assert preview.headers["content-type"] == "image/jpeg"
    assert preview.headers["cache-control"] == "no-store"
    assert preview.content == b"jpeg"


def test_capture_session_forwards_embedded_browser_input(
    client: TestClient,
) -> None:
    """Mouse and keyboard events from the web preview reach the browser."""
    provider_id = _create_provider(client)
    roi_set = _create_roi_set(client, provider_id)
    game = _create_game(
        client,
        provider_id,
        roi_set_id=roi_set["id"],
        number_of_spins=0,
    )
    started = client.post(URL, json={"game_id": game["id"]})
    session_id = started.json()["id"]
    session = screenshot_capture.manager.get_session(session_id)
    session.status = "running"

    mouse = SimpleNamespace(calls=[], move_calls=[], wheel_calls=[])
    keyboard = SimpleNamespace(calls=[])

    async def click(x: int, y: int) -> None:
        mouse.calls.append((x, y))

    async def move(x: int, y: int) -> None:
        mouse.move_calls.append((x, y))

    async def wheel(delta_x: float, delta_y: float) -> None:
        mouse.wheel_calls.append((delta_x, delta_y))

    async def press(key: str) -> None:
        keyboard.calls.append(("press", key))

    async def type_text(text: str) -> None:
        keyboard.calls.append(("type", text))

    session.page = SimpleNamespace(
        mouse=SimpleNamespace(click=click, move=move, wheel=wheel),
        keyboard=SimpleNamespace(press=press, type=type_text),
    )
    input_url = f"{URL}/{session_id}/input"

    try:
        click_response = client.post(
            input_url,
            json={"action": "click", "x": 0.5, "y": 0.25},
        )
        assert click_response.status_code == 204
        assert mouse.calls == [
            (
                round(screenshot_capture.viewport_size()[0] * 0.5),
                round(screenshot_capture.viewport_size()[1] * 0.25),
            )
        ]
        scroll_response = client.post(
            input_url,
            json={
                "action": "scroll",
                "x": 0.25,
                "y": 0.75,
                "delta_x": 12,
                "delta_y": -120,
            },
        )
        assert scroll_response.status_code == 204
        assert mouse.move_calls == [
            (
                round(screenshot_capture.viewport_size()[0] * 0.25),
                round(screenshot_capture.viewport_size()[1] * 0.75),
            )
        ]
        assert mouse.wheel_calls == [(12, -120)]

        assert client.post(
            input_url, json={"action": "type", "text": "hello"}
        ).status_code == 204
        assert client.post(
            input_url, json={"action": "press", "key": "Enter"}
        ).status_code == 204
        assert keyboard.calls == [
            ("type", "hello"),
            ("press", "Enter"),
        ]
        assert client.post(
            input_url, json={"action": "press", "key": "F12"}
        ).status_code == 422
    finally:
        screenshot_capture.manager._sessions.pop(session_id, None)


def test_refresh_rois_applies_updated_spin_button_during_capture(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Saving ROIs during capture updates the next automated spin click."""
    provider_id = _create_provider(client)
    roi_set = _create_roi_set(client, provider_id)
    game = _create_game(
        client,
        provider_id,
        roi_set_id=roi_set["id"],
        number_of_spins=0,
    )
    started = client.post(URL, json={"game_id": game["id"]})
    session_id = started.json()["id"]
    session = screenshot_capture.manager.get_session(session_id)
    session.status = "running"

    updated_game = SimpleNamespace(
        roi_set=SimpleNamespace(
            id=session.roi_set_id,
            name=roi_set["name"],
            rois=[
                SimpleNamespace(
                    name="spin_button",
                    x=80,
                    y=90,
                    width=110,
                    height=45,
                )
            ],
        )
    )

    async def get_updated_game(_db: object, game_id: int) -> object:
        assert game_id == session.game_id
        return updated_game

    monkeypatch.setattr(
        screenshot_capture.game_service, "get_game", get_updated_game
    )
    try:
        response = client.post(f"{URL}/{session_id}/refresh-rois")

        assert response.status_code == 204
        assert session.rois["spin_button"] == {
            "x": 80,
            "y": 90,
            "width": 110,
            "height": 45,
        }
    finally:
        screenshot_capture.manager._sessions.pop(session_id, None)


def test_stored_screenshots_require_a_known_game(client: TestClient) -> None:
    """Listing stored screenshots for a missing game returns 404."""
    response = client.get("/games/9999/screenshots")

    assert response.status_code == 404
    assert response.json()["detail"] == "Game not found"


def test_stored_screenshots_are_empty_without_a_folder(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A game with no capture folder has no stored screenshots."""
    monkeypatch.setattr(screenshot_capture, "SCREENSHOT_DIR", tmp_path)
    provider_id = _create_provider(client, "Screenshot Provider")
    game = _create_game(client, provider_id, name="Screenshot Game")

    response = client.get(f"/games/{game['id']}/screenshots")

    assert response.status_code == 200
    assert response.json() == []


def test_stored_screenshots_list_sessions_newest_first(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stored folders expose image URLs, counts, and capture dimensions."""
    monkeypatch.setattr(screenshot_capture, "SCREENSHOT_DIR", tmp_path)
    provider_id = _create_provider(client, "Screenshot Provider")
    game = _create_game(client, provider_id, name="Screenshot Game")

    game_folder = tmp_path / "Screenshot Provider" / "Screenshot Game"
    older = game_folder / "older-session"
    newer = game_folder / "newer-session"
    for folder in (older, newer):
        folder.mkdir(parents=True)
        for index in (1, 2):
            image = Image.new("1", (1152, 648), color=1)
            image.save(folder / f"spin_{index:04d}.png")

    os.utime(older, (1_700_000_000, 1_700_000_000))
    os.utime(newer, (1_800_000_000, 1_800_000_000))

    response = client.get(f"/games/{game['id']}/screenshots")

    assert response.status_code == 200
    sessions = response.json()
    assert [session["id"] for session in sessions] == [
        "newer-session",
        "older-session",
    ]
    assert sessions[0]["screenshot_count"] == 2
    assert sessions[0]["width"] == 1152
    assert sessions[0]["height"] == 648
    prefix = (
        "/screenshots/Screenshot%20Provider/Screenshot%20Game/newer-session"
    )
    assert sessions[0]["screenshots"] == [
        f"{prefix}/spin_0001.png",
        f"{prefix}/spin_0002.png",
    ]


def _write_session(folder: Path, count: int = 2) -> Path:
    """Create a stored session folder with black-and-white PNG frames."""
    folder.mkdir(parents=True, exist_ok=True)
    image = Image.new("1", (1152, 648), color=1)
    for index in range(1, count + 1):
        image.save(folder / f"spin_{index:04d}.png")
    return folder


def test_delete_stored_session_removes_only_that_session(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deleting one session keeps the game's other captures on disk."""
    monkeypatch.setattr(screenshot_capture, "SCREENSHOT_DIR", tmp_path)
    provider_id = _create_provider(client, "Delete Provider")
    game = _create_game(client, provider_id, name="Delete Game")
    base = tmp_path / "Delete Provider" / "Delete Game"
    removed = _write_session(base / "session-to-remove")
    kept = _write_session(base / "session-to-keep", count=3)

    response = client.delete(
        f"/games/{game['id']}/screenshots/session-to-remove"
    )

    assert response.status_code == 204
    assert not removed.exists()
    assert (kept / "spin_0003.png").is_file()
    sessions = client.get(f"/games/{game['id']}/screenshots").json()
    assert [session["id"] for session in sessions] == ["session-to-keep"]


def test_delete_all_stored_sessions_removes_the_game_folder(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deleting all screenshots removes every session for the game."""
    monkeypatch.setattr(screenshot_capture, "SCREENSHOT_DIR", tmp_path)
    provider_id = _create_provider(client, "Delete Provider")
    game = _create_game(client, provider_id, name="Delete Game")
    base = tmp_path / "Delete Provider" / "Delete Game"
    _write_session(base / "session-one")
    _write_session(base / "session-two")

    response = client.delete(f"/games/{game['id']}/screenshots")

    assert response.status_code == 204
    assert not base.exists()
    assert client.get(f"/games/{game['id']}/screenshots").json() == []


def test_delete_screenshots_handle_missing_folders(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing session is a 404, while deleting all is a no-op."""
    monkeypatch.setattr(screenshot_capture, "SCREENSHOT_DIR", tmp_path)
    provider_id = _create_provider(client, "Delete Provider")
    game = _create_game(client, provider_id, name="Delete Game")

    missing = client.delete(
        f"/games/{game['id']}/screenshots/missing-session"
    )
    delete_all = client.delete(f"/games/{game['id']}/screenshots")

    assert missing.status_code == 404
    assert delete_all.status_code == 204


def test_delete_screenshots_requires_a_known_game(
    client: TestClient,
) -> None:
    """Deleting stored screenshots for a missing game returns 404."""
    assert client.delete("/games/9999/screenshots").status_code == 404
    assert (
        client.delete("/games/9999/screenshots/session").status_code == 404
    )


def test_delete_session_rejects_invalid_folder_names(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Session names containing path syntax cannot remove other folders."""
    monkeypatch.setattr(screenshot_capture, "SCREENSHOT_DIR", tmp_path)
    provider_id = _create_provider(client, "Delete Provider")
    game = _create_game(client, provider_id, name="Delete Game")
    base = tmp_path / "Delete Provider" / "Delete Game"
    _write_session(base / "safe-session")
    outside = tmp_path / "outside"
    _write_session(outside)

    response = client.delete(
        f"/games/{game['id']}/screenshots/{quote(str(outside), safe='')}"
    )

    assert response.status_code == 404
    assert (outside / "spin_0001.png").is_file()
    assert (base / "safe-session" / "spin_0001.png").is_file()


def test_delete_session_rejects_an_active_capture(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A session cannot be deleted while its capture is still running."""
    monkeypatch.setattr(screenshot_capture, "SCREENSHOT_DIR", tmp_path)
    provider_id = _create_provider(client, "Delete Provider")
    game = _create_game(client, provider_id, name="Delete Game")
    base = tmp_path / "Delete Provider" / "Delete Game"
    session = _write_session(base / "active-session")
    monkeypatch.setattr(
        screenshot_capture.manager,
        "active_session_ids",
        lambda: {"active-session"},
    )

    response = client.delete(
        f"/games/{game['id']}/screenshots/active-session"
    )

    assert response.status_code == 409
    assert session.is_dir()


def test_delete_all_rejects_an_active_capture(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bulk deletion is blocked while any capture is running for the game."""
    monkeypatch.setattr(screenshot_capture, "SCREENSHOT_DIR", tmp_path)
    provider_id = _create_provider(client, "Delete Provider")
    game = _create_game(client, provider_id, name="Delete Game")
    base = tmp_path / "Delete Provider" / "Delete Game"
    _write_session(base / "active-session")
    monkeypatch.setattr(
        screenshot_capture.manager,
        "active_game_ids",
        lambda: {game["id"]},
    )

    response = client.delete(f"/games/{game['id']}/screenshots")

    assert response.status_code == 409
    assert base.is_dir()


def test_safe_segment_preserves_readable_names() -> None:
    """Spaces and ordinary characters are kept in folder names."""
    assert _safe_segment("Magic Stars", "game_1") == "Magic Stars"


def test_safe_segment_replaces_invalid_characters() -> None:
    """Windows path characters are replaced instead of rejected."""
    assert (
        _safe_segment('Wazdan: "Deluxe"', "provider_1")
        == "Wazdan_ _Deluxe_"
    )


def test_safe_segment_strips_trailing_dots_and_spaces() -> None:
    """Trailing dots and spaces, which Windows forbids, are removed."""
    assert _safe_segment("  Game.  ", "game_1") == "Game"


def test_safe_segment_prefixes_reserved_names() -> None:
    """Reserved Windows device names are made safe."""
    assert _safe_segment("CON", "game_1") == "_CON"


def test_safe_segment_truncates_and_uses_fallback() -> None:
    """Long names are truncated and unusable names fall back to IDs."""
    assert len(_safe_segment("x" * 200, "game_1")) == 60
    assert _safe_segment("   ", "game_1") == "game_1"
