import json
import sqlite3
from collections.abc import Callable
from typing import Any

from app.database import open_write_transaction
from app.errors import IdempotencyKeyReusedError


def execute_idempotently(
    idempotency_key: str | None,
    request_details: dict[str, Any],
    operation: Callable[[sqlite3.Connection], dict[str, Any]],
) -> dict[str, Any]:
    with open_write_transaction() as connection:
        if idempotency_key is None:
            return operation(connection)
        request_fingerprint = json.dumps(request_details, sort_keys=True)
        idempotency_record = connection.execute(
            """
            SELECT request_fingerprint, response_body
            FROM idempotency_records
            WHERE idempotency_key = ?
            """,
            (idempotency_key,),
        ).fetchone()
        if idempotency_record is not None:
            if idempotency_record[0] != request_fingerprint:
                raise IdempotencyKeyReusedError
            return json.loads(idempotency_record[1])
        response_body = operation(connection)
        connection.execute(
            """
            INSERT INTO idempotency_records (
                idempotency_key, request_fingerprint, response_body
            ) VALUES (?, ?, ?)
            """,
            (idempotency_key, request_fingerprint, json.dumps(response_body)),
        )
        return response_body
