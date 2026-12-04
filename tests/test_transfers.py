import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app import wallet
from app.database import MAX_BALANCE_PAISE, open_connection


def test_created_account_starts_with_zero_balance(client: TestClient) -> None:
    response = client.post("/accounts")

    assert response.status_code == 201
    account = response.json()
    assert account == {
        "account_id": str(UUID(account["account_id"])),
        "balance_paise": 0,
    }
    assert client.get(f"/accounts/{account['account_id']}").json() == account


def test_created_accounts_have_distinct_identifiers(client: TestClient) -> None:
    source = client.post("/accounts").json()
    destination = client.post("/accounts").json()

    assert source["account_id"] != destination["account_id"]


def test_deposit_increases_balance(
    client: TestClient, account_factory: Callable[[int], dict[str, Any]]
) -> None:
    account = account_factory(100)
    response = client.post(
        f"/accounts/{account['account_id']}/deposits", json={"amount_paise": 500}
    )

    assert response.status_code == 200
    assert response.json() == {
        "account_id": account["account_id"],
        "balance_paise": 600,
    }
    assert client.get(f"/accounts/{account['account_id']}").json() == response.json()


def test_transfer_moves_money_between_accounts(
    client: TestClient, account_factory: Callable[[int], dict[str, Any]]
) -> None:
    source = account_factory(500)
    destination = account_factory(100)

    response = client.post(
        "/transfers",
        json={
            "source_account_id": source["account_id"],
            "destination_account_id": destination["account_id"],
            "amount_paise": 200,
        },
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


@pytest.mark.parametrize("operation", ["deposit", "transfer"])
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
    operation: str,
    amount_json: str,
) -> None:
    source = account_factory(500)
    destination = account_factory(100)
    request_body = '{"amount_paise":' + amount_json + "}"
    request_path = f"/accounts/{source['account_id']}/deposits"
    if operation == "transfer":
        request_path = "/transfers"
        request_body = (
            '{"source_account_id":"' + source["account_id"] + '",'
            '"destination_account_id":"' + destination["account_id"] + '",'
            '"amount_paise":' + amount_json + "}"
        )

    response = client.post(
        request_path,
        content=request_body.encode(),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert set(response.json()["error"]) == {"code", "message"}
    assert wallet.get_account(source["account_id"]) == source
    assert wallet.get_account(destination["account_id"]) == destination


def test_valid_raw_transfer_body_moves_money(
    client: TestClient, account_factory: Callable[[int], dict[str, Any]]
) -> None:
    source = account_factory(500)
    destination = account_factory(0)
    request_body = json.dumps(
        {
            "source_account_id": source["account_id"],
            "destination_account_id": destination["account_id"],
            "amount_paise": 200,
        }
    ).encode()

    response = client.post(
        "/transfers", content=request_body, headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 200
    assert wallet.get_account(source["account_id"])["balance_paise"] == 300
    assert wallet.get_account(destination["account_id"])["balance_paise"] == 200


def test_transfer_to_same_account_is_rejected(
    client: TestClient, account_factory: Callable[[int], dict[str, Any]]
) -> None:
    account = account_factory(100)

    response = client.post(
        "/transfers",
        json={
            "source_account_id": account["account_id"],
            "destination_account_id": account["account_id"],
            "amount_paise": 50,
        },
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "same_account_transfer"
    assert wallet.get_account(account["account_id"]) == account


@pytest.mark.parametrize(
    "identifier_field", ["source_account_id", "destination_account_id"]
)
@pytest.mark.parametrize(
    "invalid_account_id", ["\ud800", "", "a" * 65, "has spaces", 123]
)
def test_malformed_account_id_in_body_is_rejected(
    client: TestClient,
    identifier_field: str,
    invalid_account_id: str | int,
) -> None:
    request_body = {
        "source_account_id": "source",
        "destination_account_id": "destination",
        "amount_paise": 1,
    }
    request_body[identifier_field] = invalid_account_id

    response = client.post(
        "/transfers",
        content=json.dumps(request_body).encode(),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


@pytest.mark.parametrize("operation", ["read", "deposit", "source", "destination"])
def test_unknown_account_is_not_found(
    client: TestClient,
    account_factory: Callable[[int], dict[str, Any]],
    operation: str,
) -> None:
    account = account_factory(0)
    if operation == "read":
        response = client.get("/accounts/does-not-exist")
    elif operation == "deposit":
        response = client.post(
            "/accounts/does-not-exist/deposits", json={"amount_paise": 1}
        )
    else:
        response = client.post(
            "/transfers",
            json={
                "source_account_id": (
                    "does-not-exist" if operation == "source" else account["account_id"]
                ),
                "destination_account_id": (
                    "does-not-exist"
                    if operation == "destination"
                    else account["account_id"]
                ),
                "amount_paise": 1,
            },
        )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "account_not_found"
    assert wallet.get_account(account["account_id"]) == account


def test_deposit_beyond_balance_limit_is_refused(
    client: TestClient, account_factory: Callable[[int], dict[str, Any]]
) -> None:
    account = account_factory(MAX_BALANCE_PAISE)

    response = client.post(
        f"/accounts/{account['account_id']}/deposits", json={"amount_paise": 1}
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "balance_limit_exceeded"
    assert wallet.get_account(account["account_id"]) == account


def test_transfer_beyond_destination_balance_limit_is_refused(
    client: TestClient, account_factory: Callable[[int], dict[str, Any]]
) -> None:
    source = account_factory(1)
    destination = account_factory(MAX_BALANCE_PAISE)

    response = client.post(
        "/transfers",
        json={
            "source_account_id": source["account_id"],
            "destination_account_id": destination["account_id"],
            "amount_paise": 1,
        },
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "balance_limit_exceeded"
    assert wallet.get_account(source["account_id"]) == source
    assert wallet.get_account(destination["account_id"]) == destination


def test_transfer_can_empty_source_and_fill_destination_to_limit(
    client: TestClient, account_factory: Callable[[int], dict[str, Any]]
) -> None:
    source = account_factory(MAX_BALANCE_PAISE)
    destination = account_factory(0)

    response = client.post(
        "/transfers",
        json={
            "source_account_id": source["account_id"],
            "destination_account_id": destination["account_id"],
            "amount_paise": MAX_BALANCE_PAISE,
        },
    )

    assert response.status_code == 200
    assert wallet.get_account(source["account_id"])["balance_paise"] == 0
    assert (
        wallet.get_account(destination["account_id"])["balance_paise"]
        == MAX_BALANCE_PAISE
    )


@pytest.mark.parametrize("request_path", ["/transfers", "/accounts/missing/deposits"])
@pytest.mark.parametrize(
    "request_body",
    [b"{", b"null", b"[]", b"{}", b'{"amount_paise":100,"unexpected":true}'],
)
def test_invalid_body_uses_consistent_error_shape(
    client: TestClient, request_path: str, request_body: bytes
) -> None:
    response = client.post(
        request_path,
        content=request_body,
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 422
    assert set(response.json()) == {"error"}
    assert set(response.json()["error"]) == {"code", "message"}
    assert response.json()["error"]["code"] == "validation_error"


@pytest.mark.parametrize("field_name", ["private-field", "\ud800"])
def test_unknown_field_is_rejected_without_echoing_its_name(
    client: TestClient,
    account_factory: Callable[[int], dict[str, Any]],
    field_name: str,
) -> None:
    account = account_factory(0)

    response = client.post(
        f"/accounts/{account['account_id']}/deposits",
        content=json.dumps({"amount_paise": 100, field_name: True}).encode(),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert set(response.json()["error"]) == {"code", "message"}
    assert field_name not in response.json()["error"]["message"]
    assert wallet.get_account(account["account_id"]) == account


def test_unknown_route_uses_consistent_error_shape(client: TestClient) -> None:
    response = client.get("/missing")

    assert response.status_code == 404
    assert response.json() == {"error": {"code": "not_found", "message": "Not Found"}}


def test_unsupported_method_keeps_allow_header(client: TestClient) -> None:
    response = client.delete("/accounts")

    assert response.status_code == 405
    assert response.json()["error"]["code"] == "method_not_allowed"
    assert response.headers["allow"] == "POST"


@pytest.mark.parametrize("balance_paise", [-1, MAX_BALANCE_PAISE + 1])
def test_database_rejects_balance_outside_limits(balance_paise: int) -> None:
    with closing(open_connection()) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO accounts (account_id, balance_paise) VALUES (?, ?)",
                ("invalid-balance", balance_paise),
            )


def test_unexpected_server_fault_stays_plain_500(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.main import app

    def fail_account_creation(*, idempotency_key: str | None = None) -> dict[str, Any]:
        raise RuntimeError("Unexpected failure")

    monkeypatch.setattr(wallet, "create_account", fail_account_creation)

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post("/accounts")

    assert response.status_code == 500
    assert response.text == "Internal Server Error"
