import json
import sqlite3
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import wallet


def test_transfer_moves_money_between_accounts(
    client: TestClient, account_factory: Callable[[int], dict[str, Any]]
) -> None:
    source = account_factory(500)
    destination = account_factory(100)

    response = client.post(
        "/transfers",
        content=json.dumps(
            {
                "source_account_id": source["account_id"],
                "destination_account_id": destination["account_id"],
                "amount_paise": 200,
            }
        ).encode(),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "source_account": {"account_id": source["account_id"], "balance_paise": 300},
        "destination_account": {
            "account_id": destination["account_id"],
            "balance_paise": 300,
        },
        "amount_paise": 200,
    }
    assert (
        client.get(f"/accounts/{source['account_id']}").json()["balance_paise"] == 300
    )
    assert (
        client.get(f"/accounts/{destination['account_id']}").json()["balance_paise"]
        == 300
    )


def test_transfer_is_refused_when_funds_are_insufficient(
    client: TestClient, account_factory: Callable[[int], dict[str, Any]]
) -> None:
    source = account_factory(100)
    destination = account_factory(200)

    response = client.post(
        "/transfers",
        json={
            "source_account_id": source["account_id"],
            "destination_account_id": destination["account_id"],
            "amount_paise": 101,
        },
    )

    assert response.status_code == 409
    assert response.json() == {
        "error": {
            "code": "insufficient_funds",
            "message": "Source account does not have enough balance",
        }
    }
    assert client.get(f"/accounts/{source['account_id']}").json() == source
    assert client.get(f"/accounts/{destination['account_id']}").json() == destination


def test_failed_credit_rolls_back_the_debit(
    account_factory: Callable[[int], dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    source = account_factory(500)
    destination = account_factory(100)
    change_balance = wallet.change_balance

    def fail_credit(
        connection: sqlite3.Connection, *, account_id: str, delta_paise: int
    ) -> None:
        if delta_paise > 0:
            raise RuntimeError("Credit failed")
        change_balance(connection, account_id=account_id, delta_paise=delta_paise)

    monkeypatch.setattr(wallet, "change_balance", fail_credit)

    with pytest.raises(RuntimeError, match="Credit failed"):
        wallet.transfer(
            source_account_id=source["account_id"],
            destination_account_id=destination["account_id"],
            amount_paise=200,
        )

    assert wallet.get_account(source["account_id"]) == source
    assert wallet.get_account(destination["account_id"]) == destination


@pytest.mark.parametrize(
    "amount_json",
    [
        "0",
        "-1",
        '"100"',
        "100.0",
        "true",
        "9007199254740992",
        "NaN",
        "Infinity",
        "1e400",
    ],
)
def test_invalid_amount_is_rejected(
    client: TestClient,
    account_factory: Callable[[int], dict[str, Any]],
    amount_json: str,
) -> None:
    source = account_factory(500)
    destination = account_factory(100)
    request_body = (
        '{"source_account_id":"' + source["account_id"] + '",'
        '"destination_account_id":"' + destination["account_id"] + '",'
        '"amount_paise":' + amount_json + "}"
    )

    response = client.post(
        "/transfers",
        content=request_body.encode(),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert response.json()["error"]["message"].startswith("body.amount_paise: ")
    assert wallet.get_account(source["account_id"]) == source
    assert wallet.get_account(destination["account_id"]) == destination


def test_validation_errors_identify_fields_and_hide_unknown_field_names(
    client: TestClient,
) -> None:
    response = client.post("/transfers", json={})

    assert response.status_code == 422
    assert response.json() == {
        "error": {
            "code": "validation_error",
            "message": "body.source_account_id: Field required",
        }
    }

    response = client.post(
        "/transfers",
        json={
            "source_account_id": "source",
            "destination_account_id": "destination",
            "amount_paise": 1,
            "client-chosen-field": True,
        },
    )

    assert response.status_code == 422
    assert response.json() == {
        "error": {
            "code": "validation_error",
            "message": "Extra inputs are not permitted",
        }
    }
