# Wallet API

A small HTTP wallet service. Accounts hold integer paise, and deposits and transfers
use atomic SQLite transactions.

Requires Python 3.12 and `uv`.

```bash
uv run uvicorn app.main:app
```

Interactive API documentation: <http://127.0.0.1:8000/docs>.
The database defaults to `wallet.db`; set `WALLET_DB_PATH` to another file path.

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
```
