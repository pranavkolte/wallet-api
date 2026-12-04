from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from http import HTTPStatus
from typing import Annotated, Any

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app import wallet
from app.database import initialize_database
from app.errors import WalletError
from app.schemas import (
    AccountResponse,
    DepositRequest,
    TransferRequest,
    TransferResponse,
)


@asynccontextmanager
async def open_application(application: FastAPI) -> AsyncIterator[None]:
    initialize_database()
    yield


app = FastAPI(title="Wallet API", lifespan=open_application)


@app.exception_handler(WalletError)
def handle_wallet_error(request: Request, exception: WalletError) -> JSONResponse:
    return JSONResponse(
        status_code=exception.status_code,
        content={"error": {"code": exception.error_code, "message": exception.message}},
    )


@app.exception_handler(RequestValidationError)
def handle_validation_error(
    request: Request, exception: RequestValidationError
) -> JSONResponse:
    validation_error = exception.errors()[0]
    message = validation_error["msg"]
    if validation_error["type"] != "extra_forbidden":
        location = ".".join(str(part) for part in validation_error["loc"])
        message = f"{location}: {message}"
    return JSONResponse(
        status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
        content={
            "error": {
                "code": "validation_error",
                "message": message,
            }
        },
    )


@app.exception_handler(HTTPException)
def handle_http_error(request: Request, exception: HTTPException) -> JSONResponse:
    return JSONResponse(
        status_code=exception.status_code,
        content={
            "error": {
                "code": HTTPStatus(exception.status_code).name.lower(),
                "message": str(exception.detail),
            }
        },
        headers=exception.headers,
    )


@app.post("/accounts", response_model=AccountResponse, status_code=HTTPStatus.CREATED)
def create_account(
    idempotency_key: Annotated[str | None, Header(min_length=1, max_length=255)] = None,
) -> dict[str, Any]:
    return wallet.create_account(idempotency_key=idempotency_key)


@app.get("/accounts/{account_id}", response_model=AccountResponse)
def get_account(account_id: str) -> dict[str, Any]:
    return wallet.get_account(account_id)


@app.post("/accounts/{account_id}/deposits", response_model=AccountResponse)
def deposit(
    account_id: str,
    deposit_request: DepositRequest,
    idempotency_key: Annotated[str | None, Header(min_length=1, max_length=255)] = None,
) -> dict[str, Any]:
    return wallet.deposit(
        account_id,
        amount_paise=deposit_request.amount_paise,
        idempotency_key=idempotency_key,
    )


@app.post("/transfers", response_model=TransferResponse)
def transfer(
    transfer_request: TransferRequest,
    idempotency_key: Annotated[str | None, Header(min_length=1, max_length=255)] = None,
) -> dict[str, Any]:
    return wallet.transfer(
        source_account_id=transfer_request.source_account_id,
        destination_account_id=transfer_request.destination_account_id,
        amount_paise=transfer_request.amount_paise,
        idempotency_key=idempotency_key,
    )
