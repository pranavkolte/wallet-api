from fastapi.testclient import TestClient

from app.main import app


def test_balance_survives_application_restart() -> None:
    with TestClient(app) as client:
        source = client.post("/accounts").json()
        destination = client.post("/accounts").json()
        response = client.post(
            f"/accounts/{source['account_id']}/deposits", json={"amount_paise": 500}
        )
        assert response.status_code == 200
        response = client.post(
            "/transfers",
            json={
                "source_account_id": source["account_id"],
                "destination_account_id": destination["account_id"],
                "amount_paise": 200,
            },
        )
        assert response.status_code == 200
        transfer = response.json()

    with TestClient(app) as client:
        assert (
            client.get(f"/accounts/{source['account_id']}").json()
            == transfer["source_account"]
        )
        assert (
            client.get(f"/accounts/{destination['account_id']}").json()
            == transfer["destination_account"]
        )
