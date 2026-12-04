from http import HTTPStatus


class WalletError(Exception):
    status_code = HTTPStatus.BAD_REQUEST
    error_code = "bad_request"
    message = "Wallet request could not be completed"


class AccountNotFoundError(WalletError):
    status_code = HTTPStatus.NOT_FOUND
    error_code = "account_not_found"
    message = "Account does not exist"


class InsufficientFundsError(WalletError):
    status_code = HTTPStatus.CONFLICT
    error_code = "insufficient_funds"
    message = "Source account does not have enough balance"


class BalanceLimitExceededError(WalletError):
    status_code = HTTPStatus.CONFLICT
    error_code = "balance_limit_exceeded"
    message = "Resulting balance would exceed the maximum balance"


class SameAccountTransferError(WalletError):
    status_code = HTTPStatus.UNPROCESSABLE_ENTITY
    error_code = "same_account_transfer"
    message = "Source and destination accounts must be different"


class IdempotencyKeyReusedError(WalletError):
    status_code = HTTPStatus.UNPROCESSABLE_ENTITY
    error_code = "idempotency_key_reused"
    message = "Idempotency key was already used for a different request"
