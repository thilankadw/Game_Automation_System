"""Tests for the isolated network capture game catalog."""

from fastapi.testclient import TestClient


def test_network_capture_csv_import_does_not_create_ocr_games(
    client: TestClient,
) -> None:
    """Network capture CSV rows remain separate from the OCR game catalog."""
    imported = client.post(
        "/network-capture/games/import-csv",
        json={
            "games": [
                {
                    "name": "MITM-only game",
                    "provider_name": "MITM-only provider",
                    "url": "https://example.test/mitm-only",
                }
            ]
        },
    )

    assert imported.status_code == 200
    result = imported.json()
    assert result["created"] == 1
    assert result["updated"] == 0
    assert result["unchanged"] == 0
    assert result["games"][0]["name"] == "MITM-only game"

    assert client.get("/network-capture/games").json() == result["games"]
    assert client.get("/games").json()["total"] == 0
    assert client.get("/game-providers").json()["total"] == 0

    updated = client.post(
        "/network-capture/games/import-csv",
        json={
            "games": [
                {
                    "name": "MITM-only game",
                    "provider_name": "MITM-only provider",
                    "url": "https://example.test/updated",
                }
            ]
        },
    )

    assert updated.status_code == 200
    assert updated.json()["created"] == 0
    assert updated.json()["updated"] == 1
    assert updated.json()["games"][0]["url"] == "https://example.test/updated"
    assert client.get("/games").json()["total"] == 0
    assert client.get("/game-providers").json()["total"] == 0
