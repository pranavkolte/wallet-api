from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.database import initialize_database
from app.main import app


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
