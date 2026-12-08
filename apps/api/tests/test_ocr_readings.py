"""Tests for stored OCR spin reading retrieval and correction."""

import sqlite3
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient


def _create_game(client: TestClient, name: str = "Burning Stars") -> int:
    """Create a provider and game, returning the game ID."""
    provider = client.post("/game-providers", json={"name": f"{name} Co"})
    assert provider.status_code == 201

    game = client.post(
        "/games",
        json={
            "name": name,
            "url": "https://example.com/game",
            "game_provider_id": provider.json()["id"],
        },
    )
    assert game.status_code == 201
    return game.json()["id"]


def _insert_reading(
    db_path: Path,
    game_id: int,
    *,
    session_id: str = "session-a",
    spin_number: int = 1,
    balance: float | None = 100.0,
    bet: float | None = 1.0,
    win: float | None = 0.0,
    is_freespin: bool | None = False,
) -> int:
    """Insert one spin reading directly into the temporary database."""
    columns = [
        "game_id",
        "session_id",
        "spin_number",
        "balance",
        "bet",
        "win",
        "balance_text",
        "bet_text",
        "win_text",
        "screenshot_path",
    ]
    values: list[object] = [
        game_id,
        session_id,
        spin_number,
        balance,
        bet,
        win,
        None,
        None,
        None,
        f"/screenshots/{session_id}/spin_{spin_number}.png",
    ]
    if is_freespin is not None:
        columns.append("is_freespin")
        values.append(is_freespin)

    placeholders = ", ".join("?" for _ in columns)
    with closing(sqlite3.connect(db_path)) as connection:
        cursor = connection.execute(
            f"INSERT INTO spin_readings ({', '.join(columns)}) "
            f"VALUES ({placeholders})",
            values,
        )
        connection.commit()
        return int(cursor.lastrowid or 0)


def test_reading_defaults_to_not_freespin(
    client: TestClient, database_path: Path
) -> None:
    """Rows inserted without an explicit flag are not free spins."""
    game_id = _create_game(client)
    _insert_reading(database_path, game_id, is_freespin=None)

    response = client.get(f"/games/{game_id}/ocr-readings")

    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["is_freespin"] is False


def test_update_reading_values_and_freespin(
    client: TestClient, database_path: Path
) -> None:
    """Operators can correct all three amounts and mark a free spin."""
    game_id = _create_game(client)
    reading_id = _insert_reading(database_path, game_id)

    response = client.patch(
        f"/games/{game_id}/ocr-readings/{reading_id}",
        json={
            "balance": 250.75,
            "bet": 0.5,
            "win": 12.25,
            "is_freespin": True,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["balance"] == 250.75
    assert body["bet"] == 0.5
    assert body["win"] == 12.25
    assert body["is_freespin"] is True

    stored = client.get(
        f"/games/{game_id}/ocr-readings", params={"session_id": "session-a"}
    ).json()["items"][0]
    assert stored["balance"] == 250.75
    assert stored["is_freespin"] is True


def test_update_reading_clears_an_amount(
    client: TestClient, database_path: Path
) -> None:
    """An explicit null clears an amount that OCR read incorrectly."""
    game_id = _create_game(client)
    reading_id = _insert_reading(database_path, game_id)

    response = client.patch(
        f"/games/{game_id}/ocr-readings/{reading_id}",
        json={"win": None},
    )

    assert response.status_code == 200
    assert response.json()["win"] is None
    assert response.json()["balance"] == 100.0


def test_update_reading_rejects_negative_amount(
    client: TestClient, database_path: Path
) -> None:
    """Amounts must not be negative."""
    game_id = _create_game(client)
    reading_id = _insert_reading(database_path, game_id)

    response = client.patch(
        f"/games/{game_id}/ocr-readings/{reading_id}",
        json={"bet": -1},
    )

    assert response.status_code == 422


def test_update_reading_rejects_unknown_reading(
    client: TestClient, database_path: Path
) -> None:
    """A reading that belongs to another game is not editable."""
    game_id = _create_game(client)
    other_game_id = _create_game(client, "Sizzling Hot")
    reading_id = _insert_reading(database_path, game_id)

    response = client.patch(
        f"/games/{other_game_id}/ocr-readings/{reading_id}",
        json={"balance": 5},
    )

    assert response.status_code == 404


def test_update_session_bet_applies_to_active_readings(
    client: TestClient, database_path: Path
) -> None:
    """One bulk call sets the fixed bet on every active reading."""
    game_id = _create_game(client)
    _insert_reading(database_path, game_id, spin_number=1, bet=1.0)
    _insert_reading(database_path, game_id, spin_number=2, bet=2.0)
    deleted_id = _insert_reading(
        database_path, game_id, spin_number=3, bet=3.0
    )
    _insert_reading(
        database_path,
        game_id,
        session_id="session-b",
        spin_number=1,
        bet=4.0,
    )
    client.delete(f"/games/{game_id}/ocr-readings/session-a/{deleted_id}")

    response = client.patch(
        f"/games/{game_id}/ocr-readings/session-a/bet",
        json={"bet": 50.0},
    )

    assert response.status_code == 200
    assert response.json()["updated_count"] == 2

    readings = client.get(
        f"/games/{game_id}/ocr-readings",
        params={"session_id": "session-a", "sort": "asc"},
    ).json()["items"]
    assert [item["bet"] for item in readings] == [50.0, 50.0]

    other_session = client.get(
        f"/games/{game_id}/ocr-readings",
        params={"session_id": "session-b"},
    ).json()["items"]
    assert other_session[0]["bet"] == 4.0
    assert other_session[0]["id"] != deleted_id


def test_update_session_bet_rejects_negative_amount(
    client: TestClient, database_path: Path
) -> None:
    """A session-wide bet must not be negative."""
    game_id = _create_game(client)
    _insert_reading(database_path, game_id)

    response = client.patch(
        f"/games/{game_id}/ocr-readings/session-a/bet",
        json={"bet": -1},
    )

    assert response.status_code == 422


def test_update_session_bet_rejects_unknown_game(
    client: TestClient, database_path: Path
) -> None:
    """A game that does not exist cannot have its readings updated."""
    game_id = _create_game(client)
    _insert_reading(database_path, game_id)

    response = client.patch(
        "/games/999999/ocr-readings/session-a/bet",
        json={"bet": 5},
    )

    assert response.status_code == 404


def test_list_ocr_sessions_aggregates_readings(
    client: TestClient, database_path: Path
) -> None:
    """Session summaries report reading totals and free-spin counts."""
    game_id = _create_game(client)
    _insert_reading(database_path, game_id, spin_number=1)
    _insert_reading(database_path, game_id, spin_number=2, is_freespin=True)
    _insert_reading(
        database_path, game_id, session_id="session-b", spin_number=1
    )

    response = client.get(f"/games/{game_id}/ocr-sessions")

    assert response.status_code == 200
    summaries = {item["session_id"]: item for item in response.json()}
    assert summaries["session-a"]["reading_count"] == 2
    assert summaries["session-a"]["freespin_count"] == 1
    assert summaries["session-b"]["reading_count"] == 1
    assert summaries["session-b"]["freespin_count"] == 0


def test_list_readings_sorts_by_spin_number(
    client: TestClient, database_path: Path
) -> None:
    """Readings can be ordered first-to-last or last-to-first."""
    game_id = _create_game(client)
    for spin_number in (3, 1, 2):
        _insert_reading(
            database_path, game_id, spin_number=spin_number
        )

    default_order = client.get(f"/games/{game_id}/ocr-readings")
    ascending = client.get(
        f"/games/{game_id}/ocr-readings", params={"sort": "asc"}
    )
    descending = client.get(
        f"/games/{game_id}/ocr-readings", params={"sort": "desc"}
    )

    assert [
        item["spin_number"] for item in default_order.json()["items"]
    ] == [3, 2, 1]
    assert [
        item["spin_number"] for item in ascending.json()["items"]
    ] == [1, 2, 3]
    assert [
        item["spin_number"] for item in descending.json()["items"]
    ] == [3, 2, 1]


def test_list_readings_rejects_unknown_sort(
    client: TestClient, database_path: Path
) -> None:
    """Only ascending and descending spin order are accepted."""
    game_id = _create_game(client)

    response = client.get(
        f"/games/{game_id}/ocr-readings", params={"sort": "random"}
    )

    assert response.status_code == 422


def test_delete_single_reading(
    client: TestClient, database_path: Path
) -> None:
    """One reading can be removed without touching the rest of the session."""
    game_id = _create_game(client)
    first_id = _insert_reading(database_path, game_id, spin_number=1)
    _insert_reading(database_path, game_id, spin_number=2)

    response = client.delete(
        f"/games/{game_id}/ocr-readings/session-a/{first_id}"
    )

    assert response.status_code == 204
    remaining = client.get(
        f"/games/{game_id}/ocr-readings", params={"session_id": "session-a"}
    ).json()["items"]
    assert [item["spin_number"] for item in remaining] == [2]

    missing = client.delete(
        f"/games/{game_id}/ocr-readings/session-a/{first_id}"
    )
    assert missing.status_code == 404


def test_delete_reading_rejects_wrong_session(
    client: TestClient, database_path: Path
) -> None:
    """A reading cannot be deleted through another session's URL."""
    game_id = _create_game(client)
    reading_id = _insert_reading(database_path, game_id)

    response = client.delete(
        f"/games/{game_id}/ocr-readings/other-session/{reading_id}"
    )

    assert response.status_code == 404


def test_deleted_readings_are_listed_for_undo(
    client: TestClient, database_path: Path
) -> None:
    """Deleting a reading keeps it available in the undo list."""
    game_id = _create_game(client)
    first_id = _insert_reading(database_path, game_id, spin_number=1)
    _insert_reading(database_path, game_id, spin_number=2)

    client.delete(f"/games/{game_id}/ocr-readings/session-a/{first_id}")

    response = client.get(
        f"/games/{game_id}/ocr-readings/session-a/deleted"
    )

    assert response.status_code == 200
    deleted = response.json()
    assert [item["spin_number"] for item in deleted] == [1]
    assert deleted[0]["deleted_at"] is not None
    assert deleted[0]["id"] == first_id


def test_deleted_readings_are_limited_and_newest_first(
    client: TestClient, database_path: Path
) -> None:
    """The undo list keeps only the requested number of newest deletions."""
    game_id = _create_game(client)
    reading_ids = [
        _insert_reading(database_path, game_id, spin_number=spin)
        for spin in range(1, 13)
    ]

    for reading_id in reading_ids:
        client.delete(f"/games/{game_id}/ocr-readings/session-a/{reading_id}")

    response = client.get(
        f"/games/{game_id}/ocr-readings/session-a/deleted",
        params={"limit": 10},
    )

    assert response.status_code == 200
    deleted = response.json()
    assert len(deleted) == 10
    assert deleted[0]["spin_number"] == 12
    assert deleted[-1]["spin_number"] == 3


def test_restore_deleted_reading(
    client: TestClient, database_path: Path
) -> None:
    """Undoing a delete puts the reading back with its corrected values."""
    game_id = _create_game(client)
    reading_id = _insert_reading(
        database_path,
        game_id,
        spin_number=7,
        balance=250.75,
        bet=0.5,
        win=12.25,
        is_freespin=True,
    )

    client.delete(f"/games/{game_id}/ocr-readings/session-a/{reading_id}")
    response = client.post(
        f"/games/{game_id}/ocr-readings/session-a/{reading_id}/restore"
    )

    assert response.status_code == 200
    restored = response.json()
    assert restored["spin_number"] == 7
    assert restored["balance"] == 250.75
    assert restored["is_freespin"] is True

    readings = client.get(
        f"/games/{game_id}/ocr-readings", params={"session_id": "session-a"}
    ).json()["items"]
    assert [item["spin_number"] for item in readings] == [7]

    undo_list = client.get(
        f"/games/{game_id}/ocr-readings/session-a/deleted"
    ).json()
    assert undo_list == []


def test_restore_rejects_unknown_reading(
    client: TestClient, database_path: Path
) -> None:
    """Only deleted readings can be restored."""
    game_id = _create_game(client)
    reading_id = _insert_reading(database_path, game_id)

    response = client.post(
        f"/games/{game_id}/ocr-readings/session-a/{reading_id}/restore"
    )

    assert response.status_code == 404


def test_deleted_readings_are_excluded_from_totals(
    client: TestClient, database_path: Path
) -> None:
    """Session summaries and game readings ignore soft-deleted rows."""
    game_id = _create_game(client)
    first_id = _insert_reading(database_path, game_id, spin_number=1)
    _insert_reading(database_path, game_id, spin_number=2, is_freespin=True)

    client.delete(f"/games/{game_id}/ocr-readings/session-a/{first_id}")

    summaries = client.get(f"/games/{game_id}/ocr-sessions").json()
    assert summaries[0]["reading_count"] == 1
    assert summaries[0]["freespin_count"] == 1

    readings = client.get(
        f"/games/{game_id}/ocr-readings", params={"session_id": "session-a"}
    ).json()
    assert readings["total"] == 1


def test_balance_check_reports_match_mismatch_and_unavailable(
    client: TestClient, database_path: Path
) -> None:
    """The default formula checks each reading against the previous balance."""
    game_id = _create_game(client)
    _insert_reading(
        database_path, game_id, spin_number=1, balance=100.0, bet=1.0, win=0.0
    )
    _insert_reading(
        database_path, game_id, spin_number=2, balance=99.0, bet=1.0, win=0.0
    )
    _insert_reading(
        database_path, game_id, spin_number=3, balance=90.0, bet=1.0, win=0.0
    )

    response = client.get(
        f"/games/{game_id}/ocr-sessions/session-a/balance-check"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["formula"] == "prev_balance - bet + win"
    assert body["total_count"] == 3
    assert body["matched_count"] == 1
    assert body["mismatched_count"] == 1
    assert body["unavailable_count"] == 1

    items = {item["spin_number"]: item for item in body["items"]}
    assert items[1]["status"] == "unavailable"
    assert items[2]["status"] == "match"
    assert items[2]["expected_balance"] == 99.0
    assert items[3]["status"] == "mismatch"
    assert items[3]["expected_balance"] == 98.0
    assert items[3]["difference"] == -8.0


def test_balance_check_uses_previous_win_formula(
    client: TestClient, database_path: Path
) -> None:
    """The previous-win rule compares against the win shown on the last spin."""
    game_id = _create_game(client)
    update = client.patch(
        f"/games/{game_id}",
        json={
            "balance_check_formula": (
                "balance = prev bal - bet + prev win"
            )
        },
    )
    assert update.status_code == 200
    assert update.json()["balance_check_formula"] == (
        "balance = prev bal - bet + prev win"
    )

    _insert_reading(
        database_path, game_id, spin_number=1, balance=100.0, bet=1.0, win=5.0
    )
    _insert_reading(
        database_path, game_id, spin_number=2, balance=104.0, bet=1.0, win=0.0
    )
    _insert_reading(
        database_path, game_id, spin_number=3, balance=103.0, bet=1.0, win=10.0
    )

    response = client.get(
        f"/games/{game_id}/ocr-sessions/session-a/balance-check"
    )

    assert response.status_code == 200
    items = {item["spin_number"]: item for item in response.json()["items"]}
    assert items[1]["status"] == "unavailable"
    assert items[2]["status"] == "match"
    assert items[2]["expected_balance"] == 104.0
    assert items[3]["status"] == "match"
    assert items[3]["expected_balance"] == 103.0


def test_balance_check_requires_exact_balance(
    client: TestClient, database_path: Path
) -> None:
    """Even a one-cent difference is reported as a mismatch."""
    game_id = _create_game(client)
    _insert_reading(
        database_path, game_id, spin_number=1, balance=100.0, bet=1.0, win=0.0
    )
    _insert_reading(
        database_path,
        game_id,
        spin_number=2,
        balance=99.01,
        bet=1.0,
        win=0.0,
    )

    body = client.get(
        f"/games/{game_id}/ocr-sessions/session-a/balance-check"
    ).json()

    assert body["items"][1]["status"] == "mismatch"
    assert body["items"][1]["difference"] == 0.01


def test_balance_check_ignores_deleted_readings(
    client: TestClient, database_path: Path
) -> None:
    """The previous active reading is used after a spin is soft-deleted."""
    game_id = _create_game(client)
    _insert_reading(
        database_path, game_id, spin_number=1, balance=100.0, bet=1.0, win=0.0
    )
    deleted_id = _insert_reading(
        database_path, game_id, spin_number=2, balance=50.0, bet=1.0, win=0.0
    )
    _insert_reading(
        database_path, game_id, spin_number=3, balance=99.0, bet=1.0, win=0.0
    )

    client.delete(f"/games/{game_id}/ocr-readings/session-a/{deleted_id}")

    body = client.get(
        f"/games/{game_id}/ocr-sessions/session-a/balance-check"
    ).json()
    items = {item["spin_number"]: item for item in body["items"]}
    assert set(items) == {1, 3}
    assert items[3]["status"] == "match"
    assert items[3]["prev_balance"] == 100.0


def test_balance_check_reports_invalid_saved_formula(
    client: TestClient, database_path: Path
) -> None:
    """A formula changed outside the API is surfaced as a validation error."""
    game_id = _create_game(client)
    with closing(sqlite3.connect(database_path)) as connection:
        connection.execute(
            "UPDATE games SET balance_check_formula = ? WHERE id = ?",
            ("balance +", game_id),
        )
        connection.commit()

    response = client.get(
        f"/games/{game_id}/ocr-sessions/session-a/balance-check"
    )

    assert response.status_code == 422
