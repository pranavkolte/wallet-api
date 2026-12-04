import sqlite3
from contextlib import closing
from typing import Any
from uuid import uuid4

from app.database import (
    MAX_BALANCE_PAISE,
    open_connection,
)
from app.errors import (
    AccountNotFoundError,
    BalanceLimitExceededError,
    InsufficientFundsError,
    SameAccountTransferError,
)
from app.idempotency import execute_idempotently


def require_balance(connection: sqlite3.Connection, account_id: str) -> int:
    account_row = connection.execute(
        "SELECT balance_paise FROM accounts WHERE account_id = ?", (account_id,)
    ).fetchone()
    if account_row is None:
        raise AccountNotFoundError
    return account_row[0]


def change_balance(
    connection: sqlite3.Connection, *, account_id: str, delta_paise: int
) -> None:
    connection.execute(
        "UPDATE accounts SET balance_paise = balance_paise + ? WHERE account_id = ?",
        (delta_paise, account_id),
    )


def create_account(*, idempotency_key: str | None = None) -> dict[str, Any]:
    def insert_account(connection: sqlite3.Connection) -> dict[str, Any]:
        account_id = str(uuid4())
        connection.execute(
            "INSERT INTO accounts (account_id, balance_paise) VALUES (?, 0)",
            (account_id,),
        )
        return {"account_id": account_id, "balance_paise": 0}

    return execute_idempotently(
        idempotency_key, {"operation": "create_account"}, insert_account
    )


def get_account(account_id: str) -> dict[str, Any]:
    with closing(open_connection()) as connection:
        balance_paise = require_balance(connection, account_id)
        return {"account_id": account_id, "balance_paise": balance_paise}


def deposit(
    account_id: str, *, amount_paise: int, idempotency_key: str | None = None
) -> dict[str, Any]:
    def credit_account(connection: sqlite3.Connection) -> dict[str, Any]:
        balance_paise = require_balance(connection, account_id)
        if balance_paise + amount_paise > MAX_BALANCE_PAISE:
            raise BalanceLimitExceededError
        change_balance(connection, account_id=account_id, delta_paise=amount_paise)
        return {"account_id": account_id, "balance_paise": balance_paise + amount_paise}

    return execute_idempotently(
        idempotency_key,
        {
            "operation": "deposit",
            "account_id": account_id,
            "amount_paise": amount_paise,
        },
        credit_account,
    )


def transfer(
    *,
    source_account_id: str,
    destination_account_id: str,
    amount_paise: int,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    if source_account_id == destination_account_id:
        raise SameAccountTransferError

    def move_money(connection: sqlite3.Connection) -> dict[str, Any]:
        source_balance_paise = require_balance(connection, source_account_id)
        destination_balance_paise = require_balance(connection, destination_account_id)
        if source_balance_paise < amount_paise:
            raise InsufficientFundsError
        if destination_balance_paise + amount_paise > MAX_BALANCE_PAISE:
            raise BalanceLimitExceededError
        change_balance(
            connection, account_id=source_account_id, delta_paise=-amount_paise
        )
        change_balance(
            connection, account_id=destination_account_id, delta_paise=amount_paise
        )
        return {
            "source_account": {
                "account_id": source_account_id,
                "balance_paise": source_balance_paise - amount_paise,
            },
            "destination_account": {
                "account_id": destination_account_id,
                "balance_paise": destination_balance_paise + amount_paise,
            },
            "amount_paise": amount_paise,
        }

    return execute_idempotently(
        idempotency_key,
        {
            "operation": "transfer",
            "source_account_id": source_account_id,
            "destination_account_id": destination_account_id,
            "amount_paise": amount_paise,
        },
        move_money,
    )
