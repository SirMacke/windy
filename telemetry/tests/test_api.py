import sqlite3

import pytest

import api
from db.data import save_sensor_reading
from db.init import initialize_db

KEY = {"X-API-Key": "test-key"}


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = str(tmp_path / "windy.db")
    initialize_db(path)
    monkeypatch.setattr(api, "DB_PATH", path)
    monkeypatch.setattr(api, "API_KEY", "test-key")
    monkeypatch.setattr(api, "REQUIRE_API_KEY", True)
    return path


@pytest.fixture
def client(db):
    return api.app.test_client()


@pytest.fixture
def day(db):
    """Three readings on one day, stored the way SQLite's CURRENT_TIMESTAMP does"""
    with sqlite3.connect(db) as conn:
        conn.executemany(
            "INSERT INTO sensor_readings (sensor_type, timestamp) VALUES ('AM2320', ?)",
            [("2023-04-06 00:00:45",), ("2023-04-06 12:00:45",), ("2023-04-06 23:58:45",)],
        )


@pytest.mark.parametrize("start, end, hours", [
    ("2023-04-06T00:00:00", "2023-04-06T23:59:59", ["00", "12", "23"]),  # the example in docs/api.md
    ("2023-04-05T00:00:00", "2023-04-06T01:00:00", ["00"]),
    ("2023-04-06 00:00:00", "2023-04-06 23:59:59", ["00", "12", "23"]),
    ("2023-04-06", "2023-04-07", ["00", "12", "23"]),
    ("2023-04-06T12:00:00.000Z", "2023-04-06T13:00:00.000Z", ["12"]),
    ("2023-04-06T14:00:00+02:00", "2023-04-06T14:30:00+02:00", ["12"]),
    ("2023-04-06T12:00:45", "2023-04-06T12:00:45", ["12"]),
    ("2023-04-06T12:00:45.500", "2023-04-06T23:00:00", []),
])
def test_time_range(client, day, start, end, hours):
    response = client.get("/api/readings/range", query_string={"start": start, "end": end})
    assert response.status_code == 200
    assert [row["timestamp"][11:13] for row in response.json] == hours


@pytest.mark.parametrize("start, end", [
    ("foo", "zzz"),
    ("2023-04-06T00:00:00", "2023-04-31T00:00:00"),
    ("2023-04-06T00:00:00 02:00", "2023-04-07"),  # an offset whose + was not escaped
    ("0001-01-01T00:00:00+02:00", "2023-04-07"),
    ("2023-04-06", ""),
])
def test_bad_time_range(client, day, start, end):
    response = client.get("/api/readings/range", query_string={"start": start, "end": end})
    assert response.status_code == 400
    assert response.json["error"]


@pytest.mark.parametrize("limit", ["-1", "0", "abc", "1.5", str(api.MAX_LIMIT + 1), "9" * 20])
def test_bad_limit(client, day, limit):
    response = client.get("/api/readings/latest", query_string={"limit": limit})
    assert response.status_code == 400
    assert response.json["error"]


@pytest.mark.parametrize("query, count", [({}, 3), ({"limit": 2}, 2), ({"limit": api.MAX_LIMIT}, 3)])
def test_good_limit(client, day, query, count):
    response = client.get("/api/readings/latest", query_string=query)
    assert response.status_code == 200
    assert len(response.json) == count


@pytest.mark.parametrize("body", [
    '["sensor_type"]', '"sensor_type"', "null", "{", "{}",
    '{"sensor_type": null}', '{"sensor_type": 5}', '{"sensor_type": ""}', '{"sensor_type": "\\ud800"}',
    '{"sensor_type": "A", "temperature": {"a": 1}}',
    '{"sensor_type": "A", "temperature": "abc"}',
    '{"sensor_type": "A", "temperature": true}',
    '{"sensor_type": "A", "humidity": Infinity}',
    '{"sensor_type": "A", "wind_speed": NaN}',
    '{"sensor_type": "A", "wind_speed": 1' + "0" * 400 + "}",
    '{"sensor_type": "A", "wind_direction": [270]}',
])
def test_bad_submission(client, body):
    response = client.post("/api/readings/submit", data=body, headers=KEY, content_type="application/json")
    assert response.status_code == 400
    assert response.json["error"]
    assert client.get("/api/readings/latest").json == []

    good = {"sensor_type": "A", "temperature": 21}
    assert client.post("/api/readings/submit", json=good, headers=KEY).status_code == 200


@pytest.mark.parametrize("values", [
    {"temperature": -5.5, "humidity": 60, "wind_speed": 3.2, "wind_direction": "NW"},
    {"temperature": 21.5, "humidity": None},
    {"temperature": 21.5, "something_else": "ignored"},
])
def test_good_submission(client, values):
    body = {"sensor_type": "Vädergivare", **values}
    assert client.post("/api/readings/submit", json=body, headers=KEY).status_code == 200
    row = client.get("/api/readings/latest", query_string={"sensor_type": "Vädergivare"}).json[0]
    for field in ("temperature", "humidity", "wind_speed", "wind_direction"):
        assert row[field] == values.get(field)


def test_numbers_sent_as_text_still_work(client):
    body = {"sensor_type": "A", "temperature": "21.5"}
    assert client.post("/api/readings/submit", json=body, headers=KEY).status_code == 200
    assert client.get("/api/readings/latest").json[0]["temperature"] == 21.5


def test_failed_insert_does_not_lock_the_database(db):
    failing = sqlite3.connect(db)
    with pytest.raises(sqlite3.IntegrityError):
        save_sensor_reading(failing, None, {"temperature": 21.5})
    # The failing connection is still open here
    other = sqlite3.connect(db, timeout=0.1)
    assert save_sensor_reading(other, "A", {"temperature": 21.5})


def test_health_time_is_utc(client):
    assert client.get("/api/health").json["timestamp"].endswith("+00:00")


def test_starts_without_the_index_when_it_cannot_be_built(db, day):
    with sqlite3.connect(db) as conn:
        conn.execute("DROP INDEX idx_sensor_readings_timestamp")
        conn.execute("CREATE TABLE idx_sensor_readings_timestamp (x)")  # makes CREATE INDEX fail
    assert initialize_db(db)
    with sqlite3.connect(db) as conn:
        assert save_sensor_reading(conn, "AM2320", {"temperature": 20.0})


def test_index_is_added_to_an_existing_database(db, day):
    with sqlite3.connect(db) as conn:
        conn.execute("DROP INDEX idx_sensor_readings_timestamp")
    initialize_db(db)
    with sqlite3.connect(db) as conn:
        plan = conn.execute(
            "EXPLAIN QUERY PLAN SELECT * FROM sensor_readings ORDER BY timestamp DESC LIMIT 10"
        ).fetchall()
        assert "USING INDEX idx_sensor_readings_timestamp" in str(plan)
        assert conn.execute("SELECT COUNT(*) FROM sensor_readings").fetchone()[0] == 3
