from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.database import MAX_BALANCE_PAISE

AmountPaise = Annotated[int, Field(strict=True, gt=0, le=MAX_BALANCE_PAISE)]
AccountId = Annotated[str, Field(pattern=r"^[0-9A-Za-z-]{1,64}$")]


class DepositRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount_paise: AmountPaise


class TransferRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_account_id: AccountId
    destination_account_id: AccountId
    amount_paise: AmountPaise


class AccountResponse(BaseModel):
    account_id: str
    balance_paise: int


class TransferResponse(BaseModel):
    source_account: AccountResponse
    destination_account: AccountResponse
    amount_paise: int
