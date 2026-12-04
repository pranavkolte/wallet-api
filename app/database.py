import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager

BUSY_TIMEOUT_SECONDS = 5
MAX_BALANCE_PAISE = 9_007_199_254_740_991


def open_connection() -> sqlite3.Connection:
    database_path = os.environ.get("WALLET_DB_PATH", "wallet.db")
    return sqlite3.connect(
        database_path,
        isolation_level=None,
        timeout=BUSY_TIMEOUT_SECONDS,
    )


def initialize_database() -> None:
    with closing(open_connection()) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute(
            f"""
            CREATE TABLE IF NOT EXISTS accounts (
                account_id TEXT PRIMARY KEY,
                balance_paise INTEGER NOT NULL
                    CHECK (balance_paise BETWEEN 0 AND {MAX_BALANCE_PAISE})
            ) STRICT
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS idempotency_records (
                idempotency_key TEXT PRIMARY KEY,
                request_fingerprint TEXT NOT NULL,
                response_body TEXT NOT NULL
            ) STRICT
            """
        )


@contextmanager
def open_write_transaction() -> Iterator[sqlite3.Connection]:
    with closing(open_connection()) as connection:
        connection.execute("BEGIN IMMEDIATE")
        try:
            yield connection
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
