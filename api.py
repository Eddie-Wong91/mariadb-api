"""HTTP interface for the five independent snapshot workflows."""
import hashlib
import json
import logging
from uuid import UUID

import pymysql
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from config import get_settings
from database import Database, DatabaseOperationError
from routes import register_tasks
from schemas import StrictModel

app = FastAPI(title="Walmart Snapshot API", version="1")


def database():
    return Database(get_settings())


@app.exception_handler(DatabaseOperationError)
async def rejected(request, exc):
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.exception_handler(pymysql.MySQLError)
async def database_failure(request, exc):
    logging.getLogger(__name__).exception("Database operation failed")
    return JSONResponse(status_code=503, content={"detail": "Database operation failed"})


@app.get("/health")
def health(db: Database = Depends(database)):
    return db.health_check()


@app.get("/v1/{task}/receipts/{request_id}")
def receipt(task: str, request_id: UUID, db: Database = Depends(database)):
    with db.transaction() as connection, connection.cursor() as cursor:
        cursor.execute(
            "SELECT response_json FROM api_request_receipts WHERE request_id=%s AND task=%s",
            (str(request_id), task),
        )
        row = cursor.fetchone()
        if not row:
            raise HTTPException(404, "No committed receipt")
        return json.loads(row["response_json"])


class Finish(StrictModel):
    run_id: str


def register_operation(task, operation, model, invoke):
    def endpoint(body: model, idempotency_key: UUID = Header(alias="Idempotency-Key"),
                 db: Database = Depends(database)):
        payload = body.model_dump(mode="json")
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        key = str(idempotency_key)
        with db.transaction() as connection, connection.cursor() as cursor:
            # A concurrent copy waits on the primary key until commit/rollback.
            cursor.execute(
                """INSERT INTO api_request_receipts (request_id, task, operation, payload_hash)
                   VALUES (%s,%s,%s,%s) ON DUPLICATE KEY UPDATE request_id=request_id""",
                (key, task, operation, digest),
            )
            cursor.execute("SELECT * FROM api_request_receipts WHERE request_id=%s FOR UPDATE", (key,))
            row = cursor.fetchone()
            if (row["task"], row["operation"], row["payload_hash"]) != (task, operation, digest):
                raise HTTPException(409, "Idempotency key already used for another request")
            if row["response_json"] is not None:
                return json.loads(row["response_json"])
            response = jsonable_encoder(invoke(db, body))
            cursor.execute("UPDATE api_request_receipts SET response_json=%s WHERE request_id=%s",
                           (json.dumps(response, ensure_ascii=False), key))
            return response

    app.add_api_route(f"/v1/{task}/{operation}", endpoint, methods=["POST"],
                      name=f"{task}-{operation}", tags=[task])


register_tasks(register_operation, Finish)
