# Wallet API

A small HTTP wallet service with accounts, deposits, balance reads, and transfers.
Balances are integer paise, stored in SQLite and preserved across server restarts.

## Run

Requires Python 3.12 or later and [uv](https://docs.astral.sh/uv/).

```bash
uv run uvicorn app.main:app
```

Interactive API documentation: <http://127.0.0.1:8000/docs>.
The database defaults to `wallet.db` in the working directory. Set `WALLET_DB_PATH`
to use another file; its parent directory must already exist. Use a file rather
than `:memory:`. Start one worker.

## Test

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

The suite keeps the two required transfer cases first in `tests/test_transfers.py`,
then checks rollback, invalid amounts, validation messages, application restart,
concurrent transfers, and idempotency. Each test uses its own temporary database.

## Walkthrough

Run these Bash commands while the server is running. Python extracts the account
IDs, so no additional JSON command-line utility is required.

```bash
base_url=http://127.0.0.1:8000
source_account_id=$(curl --fail-with-body -sS -X POST "$base_url/accounts" -H 'Content-Type: application/json' | python3 -c 'import json, sys; print(json.load(sys.stdin)["account_id"])')
destination_account_id=$(curl --fail-with-body -sS -X POST "$base_url/accounts" -H 'Content-Type: application/json' | python3 -c 'import json, sys; print(json.load(sys.stdin)["account_id"])')
idempotency_key=$(python3 -c 'from uuid import uuid4; print(uuid4())')

curl -sS -X POST "$base_url/accounts/$source_account_id/deposits" \
  -H 'Content-Type: application/json' \
  -d '{"amount_paise":500}'

curl -sS -X POST "$base_url/transfers" \
  -H 'Content-Type: application/json' \
  -H "Idempotency-Key: $idempotency_key" \
  -d "{\"source_account_id\":\"$source_account_id\",\"destination_account_id\":\"$destination_account_id\",\"amount_paise\":200}"

curl -sS -X POST "$base_url/transfers" \
  -H 'Content-Type: application/json' \
  -H "Idempotency-Key: $idempotency_key" \
  -d "{\"source_account_id\":\"$source_account_id\",\"destination_account_id\":\"$destination_account_id\",\"amount_paise\":200}"

curl -sS "$base_url/accounts/$source_account_id"
curl -sS "$base_url/accounts/$destination_account_id"

curl -sS -i -X POST "$base_url/transfers" \
  -H 'Content-Type: application/json' \
  -d "{\"source_account_id\":\"$source_account_id\",\"destination_account_id\":\"$destination_account_id\",\"amount_paise\":301}"
```

The source has 300 paise and the destination has 200. Repeating the keyed transfer
returns the original response without moving money again. The last request
returns `409 insufficient_funds`, leaving both balances unchanged. Restart the
server and repeat the two GET requests to verify persistence.

## API

| Method | Path | Success |
| --- | --- | --- |
| POST | `/accounts` | 201, account with zero balance |
| GET | `/accounts/{account_id}` | 200, current account balance |
| POST | `/accounts/{account_id}/deposits` | 200, updated account |
| POST | `/transfers` | 200, both updated accounts and the amount |

Deposits accept `amount_paise`. Transfers accept `source_account_id`,
`destination_account_id`, and `amount_paise`. Unknown body fields are rejected.
See `/docs` for the complete request and success-response schemas.

All client errors use one shape:

```json
{"error":{"code":"insufficient_funds","message":"Source account does not have enough balance"}}
```

| Status | Code | Meaning |
| --- | --- | --- |
| 404 | `account_not_found` | A referenced account does not exist |
| 409 | `insufficient_funds` | The source cannot fund the transfer |
| 409 | `balance_limit_exceeded` | The resulting balance exceeds the cap |
| 422 | `same_account_transfer` | Source and destination are equal |
| 422 | `validation_error` | An invalid body, account ID in the body, or header |
| 422 | `idempotency_key_reused` | A key was already used for a different request |

Unknown routes and unsupported methods use the same error shape with `not_found`
and `method_not_allowed`. Unexpected server faults return a plain 500. Validation
errors identify the first invalid field, for example
`body.source_account_id: Field required`. Unknown-field errors omit the location
so client-chosen field names are not echoed. Request values are never included.

## Design

Money is a positive integer amount in paise. Booleans, numeric strings, fractions,
and non-finite numbers are rejected. Amounts and balances are capped at
9,007,199,254,740,991 paise, the largest integer exactly representable by
JavaScript numbers. A balance can be zero or exactly the cap. Transfers can spend
the entire source balance.

Every write opens its own connection and uses `BEGIN IMMEDIATE`. Balance reads,
checks, and relative updates happen inside that transaction. SQLite permits one
writer at a time; transfers either debit and credit together or roll back. A
database `CHECK` constraint also enforces the balance bounds. Reads use their own
connection without taking a write transaction. Connections are closed inside the
operation that created them.

Startup initializes the schema and enables WAL. Dependencies are locked in
`uv.lock`; there is no ORM, migration framework, or additional service layer.

All three POST routes accept an optional `Idempotency-Key` header of 1 to 255
characters. Keys are global across operations. A fingerprint includes the
operation and every input, including the account ID in a deposit URL. Reusing a
key with different inputs returns 422. Use a new UUID for each intended operation.

The money change and idempotency record commit in one transaction. Only successful
responses are stored. Refused or invalid requests do not reserve the key, so
retrying a refused transfer with the same key evaluates the current balances
again. A successful replay returns the original response, including the balances
at that time; use GET for current balances. Records persist across restarts.

## Checks performed

- All 18 test cases passed across 10 test functions, including nine invalid-amount
  inputs. The suite covers successful and refused transfers, rollback, validation,
  application restart, concurrent transfers, and three idempotency scenarios:
  replay, conflicting reuse, and concurrent replay.
- The concurrency test passed ten consecutive runs. It uses 16
  threads and 400 seeded transfers between two accounts starting at 1,000 paise.
  It checks the total, nonnegative balances, and each account against successful
  transfers.
- Replacing `BEGIN IMMEDIATE` with `BEGIN` made the concurrency test fail with
  `database is locked`.
- Removing transaction handling made the rollback test fail: the source retained
  the debit after the credit raised an exception.
- Removing transactions and using stale absolute balances made the concurrency
  test fail its per-account reconciliation, even though the total was conserved
  in that run. All intentional faults were restored before continuing.
- Manual HTTP checks covered account creation, deposit, transfer, refusal,
  idempotent replay, and `/docs`. After stopping and restarting the server, the
  source still held 300 paise and the destination 200.
- Ruff lint and formatting checks pass. A token and AST scan verifies that Python
  files contain no comments or docstrings.

## Limits

- No authentication; anyone with access to the server can move money.
- SQLite allows one writer at a time. A write waits up to five seconds for a lock
  and then fails with a 500.
- Run one worker. Several workers can fail on first start while enabling WAL.
- Idempotency keys are global, never expire, and accumulate in the database.
- There is no request size limit.
- `/docs` displays FastAPI's default 422 schema instead of the actual error shape.
- Persistence was tested across process restarts, not power loss.
- Users, withdrawals, transaction history, account listing and deletion, other
  currencies, deployment, Docker, and CI are outside this implementation.

## One thing I would change

I would add timestamps and a documented retention period for idempotency keys in
`app/database.py` and `app/idempotency.py`. Keys never expire today, so the table
keeps growing. A retention window would also tell clients how long a retry is
guaranteed to replay the original response.

## Where work stopped

Accounts, deposits, balance reads, atomic transfers, persistent storage, concurrent
money operations, and idempotency are implemented and tested. Work stopped at
that scope; authentication, transaction history, deployment, and the other
features listed under Limits were left out.

## How it was built

Astra drafted the implementation plan used for the application code and tests.
Review added field locations to validation errors while keeping unknown
field names out of responses. It also removed the generated server-process test
harness and duplicate cases to keep the suite focused on the brief. The code uses
the planned FastAPI and standard-library SQLite stack, with descriptive names and
no comments or docstrings.
