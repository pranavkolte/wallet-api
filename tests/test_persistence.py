from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Client

from app.main import app

WORKER_COUNT = 16


def test_balance_survives_application_restart() -> None:
    with TestClient(app) as client:
        source = client.post("/accounts").json()
        destination = client.post("/accounts").json()
        response = client.post(
            f"/accounts/{source['account_id']}/deposits", json={"amount_paise": 500}
        )
        assert response.status_code == 200
        response = client.post(
            "/transfers",
            json={
                "source_account_id": source["account_id"],
                "destination_account_id": destination["account_id"],
                "amount_paise": 200,
            },
        )
        assert response.status_code == 200
        transfer = response.json()

    with TestClient(app) as client:
        assert (
            client.get(f"/accounts/{source['account_id']}").json()
            == transfer["source_account"]
        )
        assert (
            client.get(f"/accounts/{destination['account_id']}").json()
            == transfer["destination_account"]
        )


def test_startup_initializes_database_from_current_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_path = tmp_path / "new-wallet.db"
    monkeypatch.setenv("WALLET_DB_PATH", str(database_path))

    assert not database_path.exists()
    with TestClient(app) as client:
        response = client.post("/accounts")
        assert response.status_code == 201
        account = response.json()

    assert database_path.exists()
    with TestClient(app) as client:
        assert client.get(f"/accounts/{account['account_id']}").json() == account


def test_wallet_flow_survives_server_process_restart(
    server_factory: Callable[[], AbstractContextManager[Client]],
) -> None:
    account_headers = {"Idempotency-Key": "persistent-create"}
    deposit_headers = {"Idempotency-Key": "persistent-deposit"}
    transfer_headers = {"Idempotency-Key": "persistent-transfer"}
    with server_factory() as client:
        response = client.post("/accounts", headers=account_headers)
        assert response.status_code == 201
        source = response.json()
        response = client.post("/accounts")
        assert response.status_code == 201
        destination = response.json()
        deposit_path = f"/accounts/{source['account_id']}/deposits"
        response = client.post(
            deposit_path, json={"amount_paise": 500}, headers=deposit_headers
        )
        assert response.status_code == 200
        deposit = response.json()
        transfer_request = {
            "source_account_id": source["account_id"],
            "destination_account_id": destination["account_id"],
            "amount_paise": 200,
        }
        response = client.post(
            "/transfers", json=transfer_request, headers=transfer_headers
        )
        assert response.status_code == 200
        transfer = response.json()
        response = client.post(
            "/transfers", json=transfer_request | {"amount_paise": 301}
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "insufficient_funds"
        response = client.post(
            "/transfers",
            json=transfer_request | {"amount_paise": 201},
            headers=transfer_headers,
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "idempotency_key_reused"
        response = client.post(
            deposit_path,
            content=b'{"amount_paise":NaN}',
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_error"

        def transfer_money(request_number: int) -> dict[str, Any]:
            response = client.post(
                "/transfers",
                json=transfer_request | {"amount_paise": 50},
                headers={"Idempotency-Key": "live-concurrent-transfer"},
            )
            assert response.status_code == 200
            return response.json()

        with ThreadPoolExecutor(max_workers=WORKER_COUNT) as executor:
            responses = list(executor.map(transfer_money, range(WORKER_COUNT)))
        assert all(response == responses[0] for response in responses)
        assert responses[0]["source_account"]["balance_paise"] == 250
        assert responses[0]["destination_account"]["balance_paise"] == 250
        assert client.get("/docs").status_code == 200
        response = client.get("/openapi.json")
        assert response.status_code == 200
        assert set(response.json()["paths"]) == {
            "/accounts",
            "/accounts/{account_id}",
            "/accounts/{account_id}/deposits",
            "/transfers",
        }

    with server_factory() as client:
        response = client.get(f"/accounts/{source['account_id']}")
        assert response.status_code == 200
        assert response.json()["balance_paise"] == 250
        response = client.get(f"/accounts/{destination['account_id']}")
        assert response.status_code == 200
        assert response.json()["balance_paise"] == 250
        response = client.post("/accounts", headers=account_headers)
        assert response.status_code == 201
        assert response.json() == source
        response = client.post(
            deposit_path, json={"amount_paise": 500}, headers=deposit_headers
        )
        assert response.status_code == 200
        assert response.json() == deposit
        response = client.post(
            "/transfers", json=transfer_request, headers=transfer_headers
        )
        assert response.status_code == 200
        assert response.json() == transfer
        assert (
            client.get(f"/accounts/{source['account_id']}").json()["balance_paise"]
            == 250
        )
        assert (
            client.get(f"/accounts/{destination['account_id']}").json()["balance_paise"]
            == 250
        )
