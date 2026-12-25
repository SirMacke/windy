"""Runs index.py as a real process, with a fake I2C bus and a temporary database."""
import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

TELEMETRY = Path(__file__).parent.parent
TIMEOUT = 60


def wait_for(check):
    deadline = time.monotonic() + TIMEOUT
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.1)
    raise AssertionError("timed out")


def get(port, path):
    """Status and body, or None while the server is not up"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()
    except OSError:
        return None


def group_is_gone(pgid):
    try:
        os.killpg(pgid, 0)
        return False
    except ProcessLookupError:
        return True


@pytest.fixture
def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def db(tmp_path):
    return tmp_path / "windy.db"


@pytest.fixture
def rows(db):
    def count():
        try:
            with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
                return conn.execute("SELECT COUNT(*) FROM sensor_readings").fetchone()[0]
        except sqlite3.OperationalError:
            return 0
    return count


@pytest.fixture
def start(db, port):
    """Start index.py with one long interval, so each collector saves exactly one reading"""
    started = []

    def run(*args, **env):
        process = subprocess.Popen(
            [sys.executable, "index.py", "--interval", "3600", *args],
            cwd=TELEMETRY,
            env={
                **os.environ,
                "PYTHONPATH": str(TELEMETRY / "tests" / "fakes"),
                "DB_PATH": str(db),
                "FLASK_RUN_HOST": "127.0.0.1",
                "FLASK_RUN_PORT": str(port),
                "AM2320_ENABLED": "true",
                "API_KEY": "test-key",
                "USE_API_SUBMISSION": "false",
                # As in the .env of every station installed before this was fixed
                "FLASK_ENV": "development",
                "FLASK_DEBUG": "1",
                **env,
            },
            start_new_session=True,
        )
        started.append(process)
        return process

    yield run
    for process in started:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()


def test_collects_once_on_the_configured_port_without_debugger(start, port, rows):
    process = start()
    wait_for(rows)
    wait_for(lambda: get(port, "/api/health"))
    time.sleep(3)  # a second collector, as the reloader used to start, would save by now
    assert rows() == 1
    assert get(port, "/console")[0] == 404

    process.terminate()
    assert process.wait(TIMEOUT) == 0
    wait_for(lambda: group_is_gone(process.pid))


def test_missing_sensor_leaves_the_api_running(start, port):
    process = start(FAKE_SMBUS_FAULT="missing")
    wait_for(lambda: get(port, "/api/health"))
    time.sleep(3)
    assert process.poll() is None


def test_exits_with_an_error_when_the_collector_dies(start):
    process = start(FAKE_SMBUS_FAULT="crash")
    assert process.wait(TIMEOUT) == 1
    wait_for(lambda: group_is_gone(process.pid))


def test_exits_with_an_error_and_no_reading_when_the_api_cannot_start(start, port, rows):
    with socket.socket() as other_program:
        other_program.bind(("127.0.0.1", port))
        other_program.listen()
        process = start()
        assert process.wait(TIMEOUT) == 1
    assert rows() == 0  # systemd restarts it every 10 seconds
    wait_for(lambda: group_is_gone(process.pid))


def test_api_submission_is_honoured(start, rows):
    received = []

    class Server(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, self.headers["X-API-Key"], body))
            self.send_response(200)
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), Server) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}"
        start("--collector-only", USE_API_SUBMISSION="true", API_URL=url)
        wait_for(lambda: received)
        server.shutdown()

    assert received == [
        ("/api/readings/submit", "test-key", {"sensor_type": "AM2320", "temperature": 25.0, "humidity": 50.0})
    ]
    assert rows() == 0
