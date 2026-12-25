import runpy
import socket
import sqlite3
import sys
import types
from pathlib import Path

import pytest

import collector
from db.init import initialize_db


class WorkingSensor:
    def __init__(self, **kwargs):
        pass

    def read_data(self):
        return 21.5, 48.0


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "windy.db")
    initialize_db(path)
    with sqlite3.connect(path) as conn:
        conn.execute("DELETE FROM sensors")
        conn.executemany("INSERT INTO sensors (type) VALUES (?)", [("Broken",), ("AM2320",)])
    return path


def readings(db):
    with sqlite3.connect(db) as conn:
        return conn.execute("SELECT sensor_type, temperature, humidity FROM sensor_readings").fetchall()


def use_driver(monkeypatch, name, driver):
    module = types.SimpleNamespace(**{name: driver})
    monkeypatch.setitem(sys.modules, f"sensors.{name.lower()}", module)


def no_i2c(**kwargs):
    raise FileNotFoundError(2, "No such file or directory", "/dev/i2c-1")


def test_one_bad_sensor_does_not_stop_the_others(monkeypatch, db):
    use_driver(monkeypatch, "Broken", no_i2c)
    use_driver(monkeypatch, "AM2320", WorkingSensor)
    station = collector.SensorCollector(db)
    station.collect_data()
    station.collect_data()
    assert readings(db) == [("AM2320", 21.5, 48.0)] * 2


def test_a_missing_sensor_is_tried_again(monkeypatch, db):
    use_driver(monkeypatch, "Broken", no_i2c)
    use_driver(monkeypatch, "AM2320", no_i2c)
    station = collector.SensorCollector(db)
    station.collect_data()
    assert readings(db) == []

    use_driver(monkeypatch, "AM2320", WorkingSensor)
    station.collect_data()
    assert readings(db) == [("AM2320", 21.5, 48.0)]


def test_a_silent_api_server_does_not_block_collection(monkeypatch, db):
    monkeypatch.setattr(collector, "API_TIMEOUT", 0.2)
    with socket.socket() as silent:
        silent.bind(("127.0.0.1", 0))
        silent.listen()
        url = f"http://127.0.0.1:{silent.getsockname()[1]}"
        station = collector.SensorCollector(db, use_api=True, api_url=url)
        assert station.save_data_via_api("AM2320", {"temperature": 21.5}) is False


@pytest.mark.parametrize("env, address", [
    ({}, ("0.0.0.0", 5000)),
    ({"FLASK_RUN_HOST": "127.0.0.1", "FLASK_RUN_PORT": "5055"}, ("127.0.0.1", 5055)),
])
def test_api_address(monkeypatch, env, address):
    monkeypatch.setattr("dotenv.load_dotenv", lambda: None)
    for name in ("FLASK_RUN_HOST", "FLASK_RUN_PORT"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    config = runpy.run_path(str(Path(collector.__file__).with_name("config.py")))
    assert (config["API_HOST"], config["API_PORT"]) == address
