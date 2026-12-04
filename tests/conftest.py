import signal
import socket
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from tempfile import TemporaryFile
from threading import Event
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Client, ConnectError

from app.database import initialize_database
from app.main import app

SERVER_STARTUP_ATTEMPTS = 10
SERVER_RETRY_DELAY_SECONDS = 1
SERVER_REQUEST_TIMEOUT_SECONDS = 5
SERVER_SHUTDOWN_TIMEOUT_SECONDS = 5


@pytest.fixture(autouse=True)
def database_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    database_path = tmp_path / "wallet.db"
    monkeypatch.setenv("WALLET_DB_PATH", str(database_path))
    initialize_database()
    return database_path


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as client:
        yield client


@pytest.fixture
def account_factory(client: TestClient) -> Callable[[int], dict[str, Any]]:
    def create_account(balance_paise: int = 0) -> dict[str, Any]:
        response = client.post("/accounts")
        assert response.status_code == 201
        account = response.json()
        if balance_paise > 0:
            response = client.post(
                f"/accounts/{account['account_id']}/deposits",
                json={"amount_paise": balance_paise},
            )
            assert response.status_code == 200
            account = response.json()
        return account

    return create_account


@pytest.fixture
def server_factory(
    database_path: Path,
) -> Callable[[], AbstractContextManager[Client]]:
    @contextmanager
    def open_server() -> Iterator[Client]:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            server_port = listener.getsockname()[1]
        with TemporaryFile(mode="w+") as server_log:
            server = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "app.main:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(server_port),
                ],
                cwd=Path(__file__).resolve().parent.parent,
                stdout=server_log,
                stderr=subprocess.STDOUT,
            )
            try:
                with Client(
                    base_url=f"http://127.0.0.1:{server_port}",
                    timeout=SERVER_REQUEST_TIMEOUT_SECONDS,
                ) as client:
                    for _ in range(SERVER_STARTUP_ATTEMPTS):
                        if server.poll() is not None:
                            break
                        try:
                            response = client.get("/openapi.json")
                        except ConnectError:
                            Event().wait(SERVER_RETRY_DELAY_SECONDS)
                            continue
                        assert response.status_code == 200
                        yield client
                        return
                    server_log.seek(0)
                    raise RuntimeError("Server failed to start: " + server_log.read())
            finally:
                if server.poll() is None:
                    server.send_signal(signal.SIGINT)
                try:
                    server.wait(timeout=SERVER_SHUTDOWN_TIMEOUT_SECONDS)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()
                    raise
                assert server.returncode == 0

    return open_server
