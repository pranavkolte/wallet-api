import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import wallet
from app.database import open_connection
from app.main import app

WORKER_COUNT = 16


def test_repeated_account_creation_returns_one_account(client: TestClient) -> None:
    headers = {"Idempotency-Key": "create-once"}

    first_response = client.post("/accounts", headers=headers)
    repeated_response = client.post("/accounts", headers=headers)

    assert first_response.status_code == 201
    assert repeated_response.status_code == 201
    assert first_response.json() == repeated_response.json()
    with closing(open_connection()) as connection:
        assert connection.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 1


def test_repeated_deposit_credits_money_once(
    client: TestClient, account_factory: Callable[[int], dict[str, Any]]
) -> None:
    account = account_factory(0)
    headers = {"Idempotency-Key": "deposit-once"}
    request_path = f"/accounts/{account['account_id']}/deposits"

    first_response = client.post(
        request_path, json={"amount_paise": 100}, headers=headers
    )
    repeated_response = client.post(
        request_path, json={"amount_paise": 100}, headers=headers
    )

    assert first_response.status_code == 200
    assert repeated_response.status_code == 200
    assert first_response.json() == repeated_response.json()
    assert wallet.get_account(account["account_id"])["balance_paise"] == 100


def test_repeated_request_with_same_key_moves_money_once(
    client: TestClient, account_factory: Callable[[int], dict[str, Any]]
) -> None:
    source = account_factory(500)
    destination = account_factory(100)
    request_body = {
        "source_account_id": source["account_id"],
        "destination_account_id": destination["account_id"],
        "amount_paise": 200,
    }
    headers = {"Idempotency-Key": "transfer-once"}

    first_response = client.post("/transfers", json=request_body, headers=headers)
    repeated_response = client.post("/transfers", json=request_body, headers=headers)

    assert first_response.status_code == 200
    assert repeated_response.status_code == 200
    assert first_response.json() == repeated_response.json()
    assert wallet.get_account(source["account_id"])["balance_paise"] == 300
    assert wallet.get_account(destination["account_id"])["balance_paise"] == 300


@pytest.mark.parametrize(
    "changed_field", ["source_account_id", "destination_account_id", "amount_paise"]
)
def test_key_reused_for_different_request_is_rejected(
    client: TestClient,
    account_factory: Callable[[int], dict[str, Any]],
    changed_field: str,
) -> None:
    source = account_factory(500)
    destination = account_factory(100)
    other_account = account_factory(500)
    request_body = {
        "source_account_id": source["account_id"],
        "destination_account_id": destination["account_id"],
        "amount_paise": 100,
    }
    headers = {"Idempotency-Key": "request-fingerprint"}
    assert (
        client.post("/transfers", json=request_body, headers=headers).status_code == 200
    )
    changed_request_body = request_body | {
        changed_field: 101
        if changed_field == "amount_paise"
        else other_account["account_id"]
    }

    response = client.post("/transfers", json=changed_request_body, headers=headers)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "idempotency_key_reused"
    assert wallet.get_account(source["account_id"])["balance_paise"] == 400
    assert wallet.get_account(destination["account_id"])["balance_paise"] == 200
    assert wallet.get_account(other_account["account_id"]) == other_account


def test_key_reused_for_different_deposit_path_is_rejected(
    client: TestClient, account_factory: Callable[[int], dict[str, Any]]
) -> None:
    source = account_factory(0)
    destination = account_factory(0)
    headers = {"Idempotency-Key": "deposit-path"}
    assert (
        client.post(
            f"/accounts/{source['account_id']}/deposits",
            json={"amount_paise": 100},
            headers=headers,
        ).status_code
        == 200
    )

    response = client.post(
        f"/accounts/{destination['account_id']}/deposits",
        json={"amount_paise": 100},
        headers=headers,
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "idempotency_key_reused"
    assert wallet.get_account(destination["account_id"]) == destination


def test_idempotency_keys_are_global_across_operations(client: TestClient) -> None:
    headers = {"Idempotency-Key": "global-key"}
    response = client.post("/accounts", headers=headers)
    assert response.status_code == 201
    account = response.json()

    response = client.post(
        f"/accounts/{account['account_id']}/deposits",
        json={"amount_paise": 100},
        headers=headers,
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "idempotency_key_reused"
    assert wallet.get_account(account["account_id"]) == account


def test_concurrent_requests_with_same_key_move_money_once(
    account_factory: Callable[[int], dict[str, Any]],
) -> None:
    source = account_factory(500)
    destination = account_factory(100)

    def transfer_money(request_number: int) -> dict[str, Any]:
        return wallet.transfer(
            source_account_id=source["account_id"],
            destination_account_id=destination["account_id"],
            amount_paise=200,
            idempotency_key="concurrent-transfer",
        )

    with ThreadPoolExecutor(max_workers=WORKER_COUNT) as executor:
        responses = list(executor.map(transfer_money, range(WORKER_COUNT)))

    assert all(response == responses[0] for response in responses)
    assert wallet.get_account(source["account_id"])["balance_paise"] == 300
    assert wallet.get_account(destination["account_id"])["balance_paise"] == 300


def test_concurrent_requests_with_same_key_create_one_account() -> None:
    def create_account(request_number: int) -> dict[str, Any]:
        return wallet.create_account(idempotency_key="concurrent-account")

    with ThreadPoolExecutor(max_workers=WORKER_COUNT) as executor:
        responses = list(executor.map(create_account, range(WORKER_COUNT)))

    assert all(response == responses[0] for response in responses)
    with closing(open_connection()) as connection:
        assert connection.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 1


def test_concurrent_requests_with_same_key_credit_deposit_once(
    account_factory: Callable[[int], dict[str, Any]],
) -> None:
    account = account_factory(0)

    def deposit_money(request_number: int) -> dict[str, Any]:
        return wallet.deposit(
            account["account_id"],
            amount_paise=100,
            idempotency_key="concurrent-deposit",
        )

    with ThreadPoolExecutor(max_workers=WORKER_COUNT) as executor:
        responses = list(executor.map(deposit_money, range(WORKER_COUNT)))

    assert all(response == responses[0] for response in responses)
    assert wallet.get_account(account["account_id"])["balance_paise"] == 100


def test_replay_returns_original_response_after_balance_changes(
    client: TestClient, account_factory: Callable[[int], dict[str, Any]]
) -> None:
    source = account_factory(500)
    destination = account_factory(100)
    request_body = {
        "source_account_id": source["account_id"],
        "destination_account_id": destination["account_id"],
        "amount_paise": 200,
    }
    headers = {"Idempotency-Key": "original-balances"}
    first_response = client.post("/transfers", json=request_body, headers=headers)
    assert first_response.status_code == 200
    wallet.deposit(source["account_id"], amount_paise=100)
    wallet.deposit(destination["account_id"], amount_paise=100)

    repeated_response = client.post("/transfers", json=request_body, headers=headers)

    assert repeated_response.status_code == 200
    assert repeated_response.json() == first_response.json()
    assert wallet.get_account(source["account_id"])["balance_paise"] == 400
    assert wallet.get_account(destination["account_id"])["balance_paise"] == 400


def test_refused_request_can_succeed_when_retried_with_same_key(
    client: TestClient, account_factory: Callable[[int], dict[str, Any]]
) -> None:
    source = account_factory(0)
    destination = account_factory(0)
    request_body = {
        "source_account_id": source["account_id"],
        "destination_account_id": destination["account_id"],
        "amount_paise": 200,
    }
    headers = {"Idempotency-Key": "retry-after-refusal"}
    response = client.post("/transfers", json=request_body, headers=headers)
    assert response.status_code == 409
    wallet.deposit(source["account_id"], amount_paise=200)

    response = client.post("/transfers", json=request_body, headers=headers)
    repeated_response = client.post("/transfers", json=request_body, headers=headers)

    assert response.status_code == 200
    assert repeated_response.json() == response.json()
    assert wallet.get_account(source["account_id"])["balance_paise"] == 0
    assert wallet.get_account(destination["account_id"])["balance_paise"] == 200


def test_failed_idempotency_record_rolls_back_money_change(
    account_factory: Callable[[int], dict[str, Any]],
) -> None:
    account = account_factory(100)
    with closing(open_connection()) as connection:
        connection.execute(
            """
            CREATE TRIGGER refuse_idempotency_record
            BEFORE INSERT ON idempotency_records
            BEGIN
                SELECT RAISE(ABORT, 'Idempotency record failed');
            END
            """
        )

    with pytest.raises(sqlite3.IntegrityError, match="Idempotency record failed"):
        wallet.deposit(
            account["account_id"], amount_paise=50, idempotency_key="failed-record"
        )

    assert wallet.get_account(account["account_id"]) == account
    with closing(open_connection()) as connection:
        assert (
            connection.execute("SELECT COUNT(*) FROM idempotency_records").fetchone()[0]
            == 0
        )


@pytest.mark.parametrize("operation", ["create_account", "deposit", "transfer"])
@pytest.mark.parametrize("idempotency_key", ["", "k" * 256])
def test_invalid_idempotency_key_is_rejected(
    client: TestClient,
    account_factory: Callable[[int], dict[str, Any]],
    operation: str,
    idempotency_key: str,
) -> None:
    source = account_factory(500)
    destination = account_factory(0)
    request_path = "/accounts"
    request_body = None
    if operation == "deposit":
        request_path = f"/accounts/{source['account_id']}/deposits"
        request_body = {"amount_paise": 100}
    if operation == "transfer":
        request_path = "/transfers"
        request_body = {
            "source_account_id": source["account_id"],
            "destination_account_id": destination["account_id"],
            "amount_paise": 100,
        }
    response = client.post(
        request_path,
        json=request_body,
        headers={"Idempotency-Key": idempotency_key},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert wallet.get_account(source["account_id"]) == source
    assert wallet.get_account(destination["account_id"]) == destination
    with closing(open_connection()) as connection:
        assert connection.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 2


def test_validation_failure_does_not_reserve_idempotency_key(
    client: TestClient, account_factory: Callable[[int], dict[str, Any]]
) -> None:
    account = account_factory(0)
    request_path = f"/accounts/{account['account_id']}/deposits"
    headers = {"Idempotency-Key": "retry-after-validation"}

    response = client.post(request_path, json={"amount_paise": 0}, headers=headers)
    assert response.status_code == 422
    response = client.post(request_path, json={"amount_paise": 100}, headers=headers)

    assert response.status_code == 200
    assert wallet.get_account(account["account_id"])["balance_paise"] == 100


@pytest.mark.parametrize("idempotency_key", ["k", "k" * 255])
def test_valid_idempotency_key_length_is_accepted(
    client: TestClient, idempotency_key: str
) -> None:
    response = client.post("/accounts", headers={"Idempotency-Key": idempotency_key})

    assert response.status_code == 201


def test_idempotency_records_survive_application_restart() -> None:
    headers = {"Idempotency-Key": "persistent-account"}
    with TestClient(app) as client:
        first_response = client.post("/accounts", headers=headers)
        assert first_response.status_code == 201

    with TestClient(app) as client:
        repeated_response = client.post("/accounts", headers=headers)

    assert repeated_response.status_code == 201
    assert repeated_response.json() == first_response.json()
    with closing(open_connection()) as connection:
        assert connection.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 1
