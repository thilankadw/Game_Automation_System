"""Tests for network capture sessions and persisted traffic logs."""

import asyncio
import io
import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.routers import network_capture as network_capture_router
from app.schemas.network_capture import NetworkCaptureSessionCreate
from app.schemas.screenshot_capture import ScreenshotCaptureInput
from app.services import network_capture
from app.services.network_capture import NetworkCaptureSession

URL = "/network-capture/sessions"


def _finish_worker_probe(
    session_id: str,
    _game_id: int | None,
    _game_name: str,
    _url: str,
    _folder: str,
    _created_at: str,
    connection,
) -> None:
    """Test target that exercises the real spawn and IPC path without Chrome."""
    connection.send(
        {
            "type": "update",
            "status": "stopped",
            "record_count": 0,
            "record_counts": {"GET": 0, "POST": 0, "WS": 0},
            "log_files": [],
            "skipped_static": 0,
            "skipped_noise": 0,
            "tracker_errors": 0,
            "warning": None,
            "error": None,
            "preview_image": None,
            "launch_chain": [],
            "finished_at": datetime.now(UTC),
        }
    )
    connection.close()


def test_network_capture_requires_a_catalog_game(client: TestClient) -> None:
    """A session cannot be opened for an unknown game."""
    response = client.post(URL, json={"game_id": 9999})

    assert response.status_code == 404
    assert response.json()["detail"] == "Game not found"


def test_network_capture_validates_game_id(client: TestClient) -> None:
    """A session requires a catalog ID or a valid CSV job."""
    assert client.post(URL, json={}).status_code == 422
    assert client.post(URL, json={"game_id": 0}).status_code == 422
    assert client.post(URL, json={"game_name": "demo"}).status_code == 422
    assert (
        client.post(
            URL,
            json={
                "game_name": "demo",
                "url": "https://user:password@example.test/game",
            },
        ).status_code
        == 422
    )
    csv_job = NetworkCaptureSessionCreate.model_validate(
        {"game_name": "demo", "url": "https://example.test/game"}
    )
    assert csv_job.game_id is None


def test_network_capture_allows_fifty_active_sessions(
    client: TestClient,
    tmp_path: Path,
    monkeypatch,
) -> None:
    """The API accepts the configured 50th capture and rejects the 51st."""
    monkeypatch.setattr(network_capture, "NETWORK_LOG_DIR", tmp_path)
    manager = network_capture.NetworkCaptureManager()
    for index in range(49):
        session_id = f"{index:032x}"
        manager._sessions[session_id] = NetworkCaptureSession(
            id=session_id,
            game_id=None,
            game_name=f"Existing game {index}",
            url=f"https://example.test/{index}",
            folder=tmp_path / session_id,
            status="running",
        )
    monkeypatch.setattr(manager, "_start_worker", lambda _session: None)
    monkeypatch.setattr(network_capture_router, "manager", manager)

    fiftieth = client.post(
        URL,
        json={
            "game_name": "Game 50",
            "provider_name": "Quickspin",
            "url": "https://example.test/game-50",
        },
    )
    fifty_first = client.post(
        URL,
        json={
            "game_name": "Game 51",
            "provider_name": "Quickspin",
            "url": "https://example.test/game-51",
        },
    )

    assert fiftieth.status_code == 201
    assert fifty_first.status_code == 409
    assert fifty_first.json()["detail"] == (
        "At most 50 network captures can run at once."
    )


def test_worker_command_wait_wakes_when_input_arrives() -> None:
    """Worker commands are not held until the next preview refresh."""
    receiver, sender = network_capture.multiprocessing.Pipe()

    async def wait_for_command() -> None:
        waiting = asyncio.create_task(
            network_capture._wait_for_worker_command(receiver)
        )
        await asyncio.sleep(0.01)
        sender.send({"type": "input"})
        assert await asyncio.wait_for(waiting, timeout=0.2)

    try:
        asyncio.run(wait_for_command())
    finally:
        receiver.close()
        sender.close()


def test_worker_update_relays_stop_reason() -> None:
    """The API process retains the worker's capture stop reason."""
    receiver, sender = network_capture.multiprocessing.Pipe()
    session = NetworkCaptureSession(
        id="a" * 32,
        game_id=None,
        game_name="Demo",
        url="https://example.test/game",
        folder=Path("unused"),
    )
    worker = SimpleNamespace(connection=receiver, pending_inputs={})
    sender.send(
        {
            "type": "update",
            "status": "stopped",
            "record_count": 1,
            "record_counts": {"GET": 1, "POST": 0, "WS": 0},
            "log_files": [],
            "skipped_static": 0,
            "skipped_noise": 0,
            "tracker_errors": 0,
            "warning": None,
            "error": None,
            "stop_reason": "preview_idle_timeout",
            "preview_image": None,
            "launch_chain": [],
            "finished_at": datetime.now(UTC),
        }
    )

    try:
        network_capture.NetworkCaptureManager()._drain_worker_messages(
            session, worker
        )
    finally:
        receiver.close()
        sender.close()

    assert session.stop_reason == "preview_idle_timeout"
    assert session.record_count == 1


def test_network_capture_logs_stop_reason(
    tmp_path: Path,
) -> None:
    """Capture completion logs include the reason even before browser launch."""
    session = NetworkCaptureSession(
        id="b" * 32,
        game_id=None,
        game_name="Demo",
        url="https://example.test/game?session=secret",
        folder=tmp_path,
    )
    session.stop_event.set()

    with patch.object(network_capture.logger, "log") as log:
        asyncio.run(network_capture.NetworkCaptureManager()._run(session))

    assert session.status == "stopped"
    assert session.stop_reason == "stop_requested_before_start"
    log.assert_called_once()
    assert "stop_reason=%s" in log.call_args.args[1]
    assert "stop_requested_before_start" in log.call_args.args
    assert "session=secret" not in log.call_args.args


def test_shutdown_closes_browser_and_playwright_driver() -> None:
    """Worker shutdown releases the subprocess before its event loop closes."""
    manager = network_capture.NetworkCaptureManager()
    browser = SimpleNamespace(close=AsyncMock())
    playwright = SimpleNamespace(stop=AsyncMock())
    manager._browser = browser
    manager._playwright = playwright

    asyncio.run(manager.shutdown())

    browser.close.assert_awaited_once()
    playwright.stop.assert_awaited_once()
    assert manager._browser is None
    assert manager._playwright is None


def test_network_capture_forwards_scroll_to_the_game_page(
    monkeypatch,
) -> None:
    """Wheel input is applied at the cursor position in the browser."""
    monkeypatch.setattr(network_capture, "viewport_size", lambda: (800, 600))
    mouse_calls: list[tuple[str, float, float]] = []

    async def move(x: int, y: int) -> None:
        mouse_calls.append(("move", x, y))

    async def wheel(delta_x: float, delta_y: float) -> None:
        mouse_calls.append(("wheel", delta_x, delta_y))

    session = NetworkCaptureSession(
        id="a" * 32,
        game_id=None,
        game_name="Demo",
        url="https://example.test/game",
        folder=Path("unused"),
    )
    session.page = SimpleNamespace(
        is_closed=lambda: False,
        mouse=SimpleNamespace(move=move, wheel=wheel),
    )
    payload = ScreenshotCaptureInput.model_validate(
        {
            "action": "scroll",
            "x": 0.25,
            "y": 0.75,
            "delta_x": 12,
            "delta_y": -120,
        }
    )

    asyncio.run(
        network_capture.NetworkCaptureManager()._apply_input(session, payload)
    )

    assert mouse_calls == [
        ("move", 200, 450),
        ("wheel", 12, -120),
    ]


def test_unknown_network_capture_session_is_not_found(
    client: TestClient,
) -> None:
    """Unknown sessions cannot be read, stopped, or downloaded."""
    assert client.get(f"{URL}/does-not-exist").status_code == 404
    assert client.get(f"{URL}/does-not-exist/preview").status_code == 404
    assert client.delete(f"{URL}/does-not-exist").status_code == 404
    assert client.get(f"{URL}/does-not-exist/archive").status_code == 404


def test_stopped_preview_returns_no_content_but_live_worker_errors_remain(
    client: TestClient,
    tmp_path: Path,
    monkeypatch,
) -> None:
    """Stopped previews end quietly while unavailable active workers stay errors."""
    monkeypatch.setattr(network_capture, "NETWORK_LOG_DIR", tmp_path)
    manager = network_capture.NetworkCaptureManager()
    session_id = "a" * 32
    folder = tmp_path / "quickspin" / "demo" / session_id
    folder.mkdir(parents=True)
    stopped_session = NetworkCaptureSession(
        id=session_id,
        game_id=None,
        game_name="Demo",
        url="https://example.test/game",
        folder=folder,
        status="stopped",
    )
    manager._write_manifest(stopped_session)
    monkeypatch.setattr(network_capture_router, "manager", manager)

    stopped_preview = client.get(f"{URL}/{session_id}/preview")

    assert stopped_preview.status_code == 204

    active_session = NetworkCaptureSession(
        id="b" * 32,
        game_id=None,
        game_name="Active demo",
        url="https://example.test/active",
        folder=folder,
        status="running",
    )
    manager._sessions[active_session.id] = active_session
    active_preview = client.get(f"{URL}/{active_session.id}/preview")

    assert active_preview.status_code == 409


def test_network_capture_websocket_streams_frames_and_forwards_input(
    client: TestClient,
    monkeypatch,
) -> None:
    """A persistent socket carries preview frames and interactive input."""
    session = SimpleNamespace(status="running", preview_image=b"jpeg-frame")
    received_inputs: list[ScreenshotCaptureInput] = []

    class FakeManager:
        def get_live_session(self, _session_id: str) -> SimpleNamespace:
            return session

        async def send_input(
            self, _session_id: str, payload: ScreenshotCaptureInput
        ) -> None:
            received_inputs.append(payload)

    monkeypatch.setattr(network_capture_router, "manager", FakeManager())

    with client.websocket_connect(f"{URL}/{'a' * 32}/stream") as websocket:
        assert websocket.receive_bytes() == b"jpeg-frame"
        websocket.send_json(
            {
                "type": "input",
                "id": 1,
                "payload": {"action": "click", "x": 0.5, "y": 0.25},
            }
        )
        assert websocket.receive_json() == {
            "type": "input_result",
            "id": 1,
            "ok": True,
        }

    assert received_inputs == [
        ScreenshotCaptureInput(action="click", x=0.5, y=0.25)
    ]


def test_list_network_capture_sessions_starts_empty(
    client: TestClient,
    tmp_path: Path,
    monkeypatch,
) -> None:
    """The workspace lists persisted sessions without launching a browser."""
    monkeypatch.setattr(network_capture, "NETWORK_LOG_DIR", tmp_path)
    response = client.get(URL)

    assert response.status_code == 200
    assert response.json() == []


def test_delete_session_logs_stops_active_captures_and_keeps_history(
    client: TestClient,
    tmp_path: Path,
    monkeypatch,
) -> None:
    """Deleting logs retains metadata and stops selected live sessions."""
    monkeypatch.setattr(network_capture, "NETWORK_LOG_DIR", tmp_path)
    manager = network_capture.NetworkCaptureManager()
    session_ids = ["a" * 32, "b" * 32]
    sessions: list[NetworkCaptureSession] = []
    for index, session_id in enumerate(session_ids):
        folder = tmp_path / "2026-12-01" / "demo" / session_id
        folder.mkdir(parents=True)
        filename = f"traffic-{index}.txt"
        (folder / filename).write_text('{"type":"GET"}\n', encoding="utf-8")
        (folder / f"summary-{index}.log").write_text(
            "Capture summary", encoding="utf-8"
        )
        session = NetworkCaptureSession(
            id=session_id,
            game_id=3,
            game_name="Demo",
            url="https://example.test/game",
            folder=folder,
            status="running" if index == 0 else "stopped",
            record_count=17 + index,
            log_files=[filename, f"summary-{index}.log"],
            finished_at=datetime.now(UTC) if index else None,
        )
        sessions.append(session)
        if index == 0:
            manager._sessions[session_id] = session
        manager._write_manifest(session)

    stopped_ids: list[str] = []

    async def stop_session(session_id: str) -> None:
        stopped_ids.append(session_id)
        session = manager._sessions[session_id]
        session.status = "stopped"
        session.finished_at = datetime.now(UTC)
        manager._write_summary(session)
        manager._write_manifest(session)

    monkeypatch.setattr(network_capture_router, "manager", manager)
    monkeypatch.setattr(manager, "stop_session", stop_session)

    invalid = client.request(
        "DELETE",
        f"{URL}/logs",
        json={"session_ids": [session_ids[0], "not-a-session-id"]},
    )
    assert invalid.status_code == 404
    assert (sessions[0].folder / "traffic-0.txt").is_file()
    assert stopped_ids == []

    response = client.request(
        "DELETE",
        f"{URL}/logs",
        json={"session_ids": session_ids},
    )

    assert response.status_code == 200
    assert stopped_ids == [session_ids[0]]
    for index, item in enumerate(response.json()):
        assert item["id"] == session_ids[index]
        assert item["status"] == "stopped"
        assert item["record_count"] == 17 + index
        assert item["log_files"] == []
        assert item["logs_deleted"] is True
        assert (sessions[index].folder / "session.json").is_file()
        assert not list(sessions[index].folder.rglob("*.txt"))
        assert not list(sessions[index].folder.rglob("*.log"))

    archive_path = manager.create_archive(session_ids[0])
    try:
        with zipfile.ZipFile(archive_path) as archive:
            assert archive.namelist() == ["unknown_provider/demo/session.json"]
    finally:
        manager.remove_archive(archive_path)


def test_delete_session_history_stops_and_removes_selected_sessions(
    client: TestClient,
    tmp_path: Path,
    monkeypatch,
) -> None:
    """Full history deletion removes session folders and in-memory records."""
    monkeypatch.setattr(network_capture, "NETWORK_LOG_DIR", tmp_path)
    manager = network_capture.NetworkCaptureManager()
    session_ids = ["c" * 32, "d" * 32]
    sessions: list[NetworkCaptureSession] = []
    for index, session_id in enumerate(session_ids):
        folder = tmp_path / "2026-12-01" / "demo" / session_id
        (folder / "legacy").mkdir(parents=True)
        session = NetworkCaptureSession(
            id=session_id,
            game_id=3,
            game_name="Demo",
            url="https://example.test/game",
            folder=folder,
            status="running" if index == 0 else "stopped",
            record_count=17 + index,
            log_files=[f"traffic-{index}.txt"],
        )
        sessions.append(session)
        (folder / "session.json").write_text("{}", encoding="utf-8")
        (folder / "traffic.txt").write_text("traffic", encoding="utf-8")
        (folder / "legacy" / "legacy.txt").write_text(
            "legacy traffic", encoding="utf-8"
        )
        manager._sessions[session_id] = session
        manager._session_folders[session_id] = folder

    stopped_ids: list[str] = []

    async def stop_session(session_id: str) -> None:
        stopped_ids.append(session_id)
        manager._sessions[session_id].status = "stopped"

    monkeypatch.setattr(network_capture_router, "manager", manager)
    monkeypatch.setattr(manager, "stop_session", stop_session)

    invalid = client.request(
        "DELETE",
        f"{URL}/history",
        json={"session_ids": [session_ids[0], "not-a-session-id"]},
    )
    assert invalid.status_code == 404
    assert stopped_ids == []
    assert all(session.folder.is_dir() for session in sessions)

    response = client.request(
        "DELETE",
        f"{URL}/history",
        json={"session_ids": session_ids},
    )

    assert response.status_code == 204
    assert stopped_ids == [session_ids[0]]
    assert all(not session.folder.exists() for session in sessions)
    assert all(session_id not in manager._sessions for session_id in session_ids)
    assert all(
        session_id not in manager._session_folders for session_id in session_ids
    )
    assert manager.list_sessions() == []


def test_download_archives_one_hierarchical_session(
    client: TestClient,
    tmp_path: Path,
    monkeypatch,
) -> None:
    """A session archive contains only files from its date/game/session path."""
    monkeypatch.setattr(network_capture, "NETWORK_LOG_DIR", tmp_path)
    session_id = "a" * 32
    session_folder = tmp_path / "2026-12-01" / "demo" / session_id
    session_folder.mkdir(parents=True)
    session = NetworkCaptureSession(
        id=session_id,
        game_id=None,
        game_name="Demo Game",
        provider_name="Quickspin",
        url="https://example.test/game",
        folder=session_folder,
        status="stopped",
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    network_capture.NetworkCaptureManager()._write_manifest(session)
    expected_log = '{"type":"GET"},\n'
    filename = "20261201_GET_abcd_api_example_test_Demo.txt"
    (session_folder / filename).write_text(
        expected_log, encoding="utf-8"
    )
    (session_folder / "summary_20261201_abcd.log").write_text(
        "POST: 0\n", encoding="utf-8"
    )
    legacy_filename = "20261201_GET_abcd-192.0.2.3.txt"
    legacy_folder = session_folder / "legacy"
    legacy_folder.mkdir()
    (legacy_folder / legacy_filename).write_text(
        '{"type":"GET"},\n', encoding="utf-8"
    )

    other_session_id = "b" * 32
    other_folder = (
        tmp_path / "2026-12-01" / "demo" / other_session_id
    )
    other_folder.mkdir()
    other_session = NetworkCaptureSession(
        id=other_session_id,
        game_id=None,
        game_name="Demo",
        url="https://example.test/other-game",
        folder=other_folder,
        status="stopped",
        created_at=datetime(2026, 12, 1, 1, tzinfo=UTC),
    )
    network_capture.NetworkCaptureManager()._write_manifest(other_session)
    (other_folder / "another-session.txt").write_text(
        "other session", encoding="utf-8"
    )

    listing = client.get(URL)
    response = client.get(f"{URL}/{session_id}/archive")

    assert listing.status_code == 200
    assert len(listing.json()) == 2
    first_session = next(
        item for item in listing.json() if item["id"] == session_id
    )
    assert filename in first_session["log_files"]
    assert legacy_filename in first_session["log_files"]
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert set(archive.namelist()) == {
            f"quickspin/demo_game/legacy/{legacy_filename}",
            f"quickspin/demo_game/{filename}",
            "quickspin/demo_game/session.json",
            "quickspin/demo_game/summary_20261201_abcd.log",
        }
        assert archive.read(
            f"quickspin/demo_game/{filename}"
        ).decode("utf-8").replace("\r\n", "\n") == expected_log
        assert "another-session.txt" not in archive.namelist()
    assert response.headers["content-disposition"].endswith(
        'filename="demo_game_2026-12-01_00-00-00_UTC.zip"'
    )


def test_capture_records_keep_binary_payloads_and_omit_auth_headers() -> None:
    """Logs preserve binary payload bytes without persisting secret headers."""
    record: dict[str, object] = {}
    manager = network_capture.NetworkCaptureManager()

    manager._add_payload(record, "responseBody", b"\x00\xff")
    headers = manager._format_headers(
        {
            "content-type": "application/octet-stream",
            "authorization": "Bearer secret",
            "cookie": "session=secret",
        }
    )

    assert record["responseBodyBase64"] == "AP8="
    assert record["responseBodyEncoding"] == "base64"
    assert "content-type: application/octet-stream" in headers
    assert "authorization" not in headers.lower()
    assert "cookie" not in headers.lower()


def test_http_capture_writes_a_combined_parser_compatible_record(
    tmp_path: Path,
) -> None:
    """A dynamic HTTP response stores both request and response evidence."""
    manager = network_capture.NetworkCaptureManager()
    session = NetworkCaptureSession(
        id="c" * 32,
        game_id=3,
        game_name="Demo",
        url="https://example.test/game",
        folder=tmp_path,
    )
    request = SimpleNamespace(
        method="POST",
        url="https://game-api.other.net/round",
        resource_type="xhr",
        post_data_buffer=b'{"round":1}',
        timing={"startTime": 2000},
        all_headers=AsyncMock(
            return_value={
                "content-type": "application/json",
                "authorization": "Bearer secret",
            }
        ),
    )
    response = SimpleNamespace(
        request=request,
        status=200,
        all_headers=AsyncMock(
            return_value={"content-type": "application/json"}
        ),
        server_addr=AsyncMock(
            return_value={"ipAddress": "192.0.2.3", "port": 443}
        ),
        body=AsyncMock(return_value=b'{"win":4}'),
    )

    async def record_response() -> None:
        await manager._record_response(session, response)

    asyncio.run(record_response())
    filename = next(
        filename
        for filename in session.log_files
        if (tmp_path / filename).is_file() and filename.endswith(".txt")
    )
    records = [
        json.loads(line.rstrip(",\r\n"))
        for line in (tmp_path / filename).read_text(encoding="utf-8").splitlines()
    ]

    assert len(records) == 1
    assert records[0]["type"] == "POST"
    assert records[0]["requestBody"] == '{"round":1}'
    assert records[0]["responseBody"] == '{"win":4}'
    assert "authorization" not in records[0]["requestHeaders"].lower()
    assert records[0]["launch"]["game"] == "Demo"
    assert records[0]["launch"]["gameSource"] == "catalog"
    assert records[0]["connAddress"] == ["192.0.2.3", 443]
    assert filename.startswith("20") and "_POST_cccccccc_example.test_Demo" in filename
    manager._write_record(
        session,
        {
            "type": "GET",
            "url": "https://api.example.test/status",
            "host": "api.example.test",
            "requestHeaders": "",
            "responseHeaders": "",
        },
    )
    manager._write_summary(session)

    traffic_files = [name for name in session.log_files if name.endswith(".txt")]
    assert any("_POST_cccccccc_example.test_Demo" in name for name in traffic_files)
    assert any("_GET_cccccccc_example.test_Demo" in name for name in traffic_files)
    assert session.record_counts == {"GET": 1, "POST": 1, "WS": 0}
    assert session.legacy_record_count == 1
    summary = next(tmp_path.glob("summary_*.log")).read_text(encoding="utf-8")
    assert "POST: 1" in summary
    assert "GET: 1" in summary


def test_http_static_responses_are_kept_in_the_legacy_copy(
    tmp_path: Path,
) -> None:
    """Static responses filtered from the primary logs remain downloadable."""
    manager = network_capture.NetworkCaptureManager()
    session = NetworkCaptureSession(
        id="d" * 32,
        game_id=None,
        game_name="Imported demo",
        url="https://example.test/game",
        folder=tmp_path,
    )
    request = SimpleNamespace(
        method="GET",
        url="https://cdn.example.test/assets/game.js",
        resource_type="script",
        post_data_buffer=None,
        timing={"startTime": 2000},
        all_headers=AsyncMock(
            return_value={"cookie": "session=secret"}
        ),
    )
    response = SimpleNamespace(
        request=request,
        status=200,
        all_headers=AsyncMock(
            return_value={"content-type": "application/javascript"}
        ),
        server_addr=AsyncMock(
            return_value={"ipAddress": "192.0.2.4", "port": 443}
        ),
        body=AsyncMock(return_value=b"console.log('game');"),
    )

    asyncio.run(manager._record_response(session, response))

    legacy_files = list((tmp_path / "legacy").glob("*.txt"))
    assert len(legacy_files) == 1
    legacy_record = json.loads(
        legacy_files[0].read_text(encoding="utf-8").removesuffix(",\n")
    )
    assert legacy_record["type"] == "GET"
    assert legacy_record["responseBody"] == "console.log('game');"
    assert "cookie" not in legacy_record["requestHeaders"].lower()
    assert session.record_count == 0
    assert session.skipped_static == 1
    assert legacy_files[0].name in session.log_files


def test_websocket_frames_use_legacy_fields_and_separate_log_file(
    tmp_path: Path,
) -> None:
    """WebSocket traffic is recorded as directional WS frame records."""
    manager = network_capture.NetworkCaptureManager()
    session = NetworkCaptureSession(
        id="e" * 32,
        game_id=None,
        game_name="Imported demo",
        url="https://example.test/game",
        folder=tmp_path,
    )

    manager._record_websocket_frame(
        session,
        "wss://socket.example.test/game",
        '{"move":1}',
        from_client=True,
    )
    manager._record_websocket_frame(
        session,
        "wss://socket.example.test/game",
        '{"state":"ok"}',
        from_client=False,
    )

    filename = next(
        filename
        for filename in session.log_files
        if (tmp_path / filename).is_file() and filename.endswith(".txt")
    )
    records = [
        json.loads(line.rstrip(",\r\n"))
        for line in (tmp_path / filename).read_text(encoding="utf-8").splitlines()
    ]

    assert [record["type"] for record in records] == ["WS", "WS"]
    assert records[0]["requestBody"] == '{"move":1}'
    assert records[0]["responseHeaders"] == ""
    assert records[1]["requestHeaders"] == ""
    assert records[1]["responseBody"] == '{"state":"ok"}'
    assert records[0]["launch"]["gameSource"] == "csv"
    assert session.record_counts["WS"] == 2


def test_session_manifest_records_network_log_metadata(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """The standalone session folder contains a readable status manifest."""
    monkeypatch.setattr(network_capture, "NETWORK_LOG_DIR", tmp_path)
    folder = tmp_path / ("b" * 32)
    folder.mkdir()
    session = network_capture.NetworkCaptureSession(
        id=folder.name,
        game_id=3,
        game_name="Demo",
        url="https://example.test/game",
        folder=folder,
        status="stopped",
        record_count=4,
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
    )

    network_capture.NetworkCaptureManager()._write_manifest(session)

    manifest = json.loads((folder / "session.json").read_text("utf-8"))
    assert manifest["status"] == "stopped"
    assert manifest["record_count"] == 4
    assert manifest["log_filename"] == "logs.zip"
    assert manifest["log_files"] == []


def test_stale_running_manifest_is_marked_failed_after_restart(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """A session from a previous API process is not shown as still live."""
    monkeypatch.setattr(network_capture, "NETWORK_LOG_DIR", tmp_path)
    session_id = "d" * 32
    folder = tmp_path / session_id
    folder.mkdir()
    (folder / "session.json").write_text(
        json.dumps(
            {
                "id": session_id,
                "status": "running",
                "record_count": 1,
                "created_at": datetime(2026, 12, 1, tzinfo=UTC).isoformat(),
            }
        ),
        encoding="utf-8",
    )

    session = network_capture.NetworkCaptureManager().get_session(session_id)

    assert session["status"] == "failed"
    assert "restarted" in session["error"]
    assert session["preview_available"] is False


def test_csv_job_starts_without_creating_a_catalog_game(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """CSV jobs create an isolated log session without changing the catalog."""
    monkeypatch.setattr(network_capture, "NETWORK_LOG_DIR", tmp_path)
    manager = network_capture.NetworkCaptureManager()

    async def finish_session(session: NetworkCaptureSession) -> None:
        session.status = "stopped"
        session.finished_at = datetime.now(UTC)
        manager._write_summary(session)
        manager._write_manifest(session)

    def start_worker(session: NetworkCaptureSession) -> None:
        session.task = asyncio.create_task(finish_session(session))

    monkeypatch.setattr(manager, "_start_worker", start_worker)

    async def start_job() -> NetworkCaptureSession:
        session, reused = await manager.start_session(
            None,
            None,
            game_name="Imported demo",
            url="https://example.test/imported-demo",
            provider_name="Quickspin",
        )
        assert not reused
        assert session.game_id is None
        assert session.game_name == "Imported demo"
        assert session.provider_name == "Quickspin"
        assert session.url == "https://example.test/imported-demo"
        assert session.task is not None
        await session.task
        return session

    session = asyncio.run(start_job())

    folder = session.folder
    assert folder.name == session.id
    assert folder.parent.name == datetime.now(UTC).strftime("%Y-%m-%d")
    assert folder.parent.parent.name == "imported_demo"
    assert folder.parent.parent.parent.name == "quickspin"
    datetime.strptime(folder.parent.name, "%Y-%m-%d")
    assert any(path.name.startswith("summary_") for path in folder.iterdir())
    manifest = json.loads((folder / "session.json").read_text("utf-8"))
    assert manifest["status"] == "stopped"
    assert manifest["provider_name"] == "Quickspin"
    assert manifest["log_filename"] == "logs.zip"


def test_each_game_session_starts_its_own_worker_process(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """Two parallel sessions run in distinct spawned processes."""
    monkeypatch.setattr(
        network_capture, "_network_capture_worker", _finish_worker_probe
    )
    spawn_context = network_capture.multiprocessing.get_context("spawn")
    processes = []

    def create_process(**kwargs):
        process = spawn_context.Process(**kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(
        network_capture.multiprocessing,
        "get_context",
        lambda _method: SimpleNamespace(
            Pipe=spawn_context.Pipe,
            Process=create_process,
        ),
    )
    manager = network_capture.NetworkCaptureManager()
    sessions = [
        NetworkCaptureSession(
            id=f"{index:x}" * 32,
            game_id=None,
            game_name=f"Game {index}",
            url=f"https://example.test/game-{index}",
            folder=tmp_path / str(index),
        )
        for index in (1, 2)
    ]
    for session in sessions:
        session.folder.mkdir()

    process_ids: list[int] = []

    async def start_workers() -> None:
        for session in sessions:
            manager._start_worker(session)
        process_ids.extend(process.pid for process in processes)
        await asyncio.gather(*(session.task for session in sessions))

    asyncio.run(start_workers())

    assert [session.status for session in sessions] == ["stopped", "stopped"]
    assert all(session.task is not None and session.task.done() for session in sessions)
    assert len({session.folder for session in sessions}) == 2
    assert len(set(process_ids)) == 2
