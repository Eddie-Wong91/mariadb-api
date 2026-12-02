"""Run against a freshly migrated disposable MariaDB using environment settings."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from fastapi.testclient import TestClient

from api import app


def main():
    with TestClient(app) as client:
        assert client.get("/health").json()["schema_ready"]
        key = str(uuid4())
        headers = {"Idempotency-Key": key}
        prefix = "/v1/inventory"
        body = {"source_type": "INLINE_DIALOG", "targets": [{"item_id": "123"}]}

        def start(_):
            response = client.post(prefix + "/start", headers=headers, json=body)
            response.raise_for_status()
            return response.json()

        with ThreadPoolExecutor(max_workers=4) as workers:
            starts = list(workers.map(start, range(4)))
        assert all(result == starts[0] for result in starts)
        receipt = client.get(prefix + "/receipts/" + key)
        assert receipt.json() == starts[0]
        changed = {**body, "targets": [{"item_id": "456"}]}
        assert client.post(prefix + "/start", headers=headers, json=changed).status_code == 409
        run_id = starts[0]["run_id"]
        write_key = str(uuid4())
        write_headers = {"Idempotency-Key": write_key}
        data = {"run_id": run_id, "row": {"item_id": "456", "snapshot_status": "NOT_FOUND"}}
        assert client.post(prefix + "/submit", headers=write_headers, json=data).status_code == 409
        assert client.get(prefix + "/receipts/" + write_key).status_code == 404
        data["row"]["item_id"] = "123"
        write = client.post(prefix + "/submit", headers=write_headers, json=data)
        write.raise_for_status()
        assert write.json()["verified"]
        finish = client.post(prefix + "/finish", headers={"Idempotency-Key": str(uuid4())},
                             json={"run_id": run_id})
        finish.raise_for_status()
        assert client.post(prefix + "/submit", headers=write_headers, json=data).json() == write.json()
    print("HTTP concurrency, replay, conflict, rollback, finish and receipts passed")


if __name__ == "__main__":
    main()
