from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from fastapi.testclient import TestClient

from app import wallet

WORKER_COUNT = 16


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


def test_key_reused_for_different_request_is_rejected(
    client: TestClient, account_factory: Callable[[int], dict[str, Any]]
) -> None:
    source = account_factory(500)
    destination = account_factory(100)
    request_body = {
        "source_account_id": source["account_id"],
        "destination_account_id": destination["account_id"],
        "amount_paise": 200,
    }
    headers = {"Idempotency-Key": "request-fingerprint"}
    response = client.post("/transfers", json=request_body, headers=headers)
    assert response.status_code == 200

    response = client.post(
        "/transfers", json=request_body | {"amount_paise": 201}, headers=headers
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "idempotency_key_reused"
    assert wallet.get_account(source["account_id"])["balance_paise"] == 300
    assert wallet.get_account(destination["account_id"])["balance_paise"] == 300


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
