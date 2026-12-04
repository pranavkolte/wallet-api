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

`uv run pytest` includes an end-to-end test that starts Uvicorn, makes real HTTP
requests, stops the server, and starts a new process against the same database.
Each test uses its own temporary database.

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
errors include only the first validation message; request values and field names
are omitted.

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

- All 90 tests passed. The suite covers successful and refused transfers, rollback, strict
  validation, balance boundaries, account lookup, client errors, persistence,
  concurrency, and idempotency.
- The concurrency suite passed ten consecutive runs. Its main test uses 16
  threads and 400 seeded transfers between two accounts starting at 1,000 paise.
  It checks the total, nonnegative balances, and each account against successful
  transfers. Separate tests cover concurrent deposits and HTTP requests.
- Replacing `BEGIN IMMEDIATE` with `BEGIN` made the concurrency test fail with
  `database is locked`.
- Removing transaction handling made the rollback test fail: the source retained
  the debit after the credit raised an exception.
- Removing transactions and using stale absolute balances made the concurrency
  test fail its per-account reconciliation, even though the total was conserved
  in that run. All intentional faults were restored before continuing.
- The live end-to-end test checks account creation, deposit, transfer, refusal,
  invalid input, concurrent replay, `/docs`, and `/openapi.json`. It shuts down the
  server with SIGINT, starts another process, and verifies both balances and
  replays of account creation, deposit, and transfer.
- Ruff lint and formatting checks pass. A token and AST scan verifies that Python
  files contain no comments or docstrings.
- A fresh clone from the public repository installed its locked dependencies and
  passed all 90 tests, lint, and formatting checks. The exact run command and curl
  walkthrough above were executed from that clone. After stopping and restarting
  its server, the source still held 300 paise and the destination 200; `/docs`
  returned 200.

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

Awaiting the author's wording after reviewing the code, as required by the local
implementation plan.

## Where work stopped

Accounts, deposits, balance reads, atomic transfers, persistent storage, concurrent
money operations, and idempotency are implemented and tested. The author review
sections remain pending. No additional product features were added.

## How it was built

Awaiting the author's account of the planning and implementation, as required by
the local implementation plan.
