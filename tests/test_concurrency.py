import random
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from app import wallet
from app.errors import InsufficientFundsError

WORKER_COUNT = 16
TRANSFER_COUNT = 400
INITIAL_BALANCE_PAISE = 1_000
MAX_TRANSFER_PAISE = 700
RANDOM_SEED = 42


def test_concurrent_transfers_neither_create_nor_destroy_money(
    account_factory: Callable[[int], dict[str, Any]],
) -> None:
    source = account_factory(INITIAL_BALANCE_PAISE)
    destination = account_factory(INITIAL_BALANCE_PAISE)
    random_generator = random.Random(RANDOM_SEED)
    transfer_requests = []
    for _ in range(TRANSFER_COUNT):
        is_forward = random_generator.choice([True, False])
        source_account_id = (
            source["account_id"] if is_forward else destination["account_id"]
        )
        destination_account_id = (
            destination["account_id"] if is_forward else source["account_id"]
        )
        amount_paise = random_generator.randint(1, MAX_TRANSFER_PAISE)
        transfer_requests.append(
            (source_account_id, destination_account_id, amount_paise)
        )

    def move_money(
        transfer_details: tuple[str, str, int],
    ) -> tuple[str, str, int] | None:
        source_account_id, destination_account_id, amount_paise = transfer_details
        try:
            wallet.transfer(
                source_account_id=source_account_id,
                destination_account_id=destination_account_id,
                amount_paise=amount_paise,
            )
        except InsufficientFundsError:
            return None
        return transfer_details

    with ThreadPoolExecutor(max_workers=WORKER_COUNT) as executor:
        transfer_results = list(executor.map(move_money, transfer_requests))

    successful_transfers = [
        transfer_details
        for transfer_details in transfer_results
        if transfer_details is not None
    ]
    assert successful_transfers
    expected_balances_paise = {
        source["account_id"]: INITIAL_BALANCE_PAISE,
        destination["account_id"]: INITIAL_BALANCE_PAISE,
    }
    for source_account_id, destination_account_id, amount_paise in successful_transfers:
        expected_balances_paise[source_account_id] -= amount_paise
        expected_balances_paise[destination_account_id] += amount_paise

    source_balance_paise = wallet.get_account(source["account_id"])["balance_paise"]
    destination_balance_paise = wallet.get_account(destination["account_id"])[
        "balance_paise"
    ]
    assert source_balance_paise + destination_balance_paise == 2 * INITIAL_BALANCE_PAISE
    assert source_balance_paise >= 0
    assert destination_balance_paise >= 0
    assert source_balance_paise == expected_balances_paise[source["account_id"]]
    assert (
        destination_balance_paise == expected_balances_paise[destination["account_id"]]
    )
