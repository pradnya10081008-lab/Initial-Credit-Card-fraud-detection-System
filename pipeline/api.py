"""Pub/Sub push endpoints, served by Cloud Run.

Response codes are the contract with Pub/Sub:
    2xx   message handled (including "rejected and stored": a bad message must not be redelivered forever)
    5xx   transient problem (database down): Pub/Sub retries with backoff, then dead-letters after max attempts
Authentication is Cloud Run IAM: the service is deployed with --no-allow-unauthenticated and the push subscription's
service account holds roles/run.invoker, so only Pub/Sub can call it."""
import base64
import logging

import pandas as pd
from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field

from pipeline import alerts
from pipeline.db import Repository, get_engine
from pipeline.logging_setup import setup_logging
from pipeline.netlogs.normalize import parse_payload
from pipeline.schema import MappingError, load_mapping
from pipeline.scoring import Scorer
from pipeline.settings import load_settings
from pipeline.sources.pubsub import decode_transactions
from pipeline.worker import ingest_network_payloads, process_frame
from pipeline.security import Authenticator, RateLimiter, load_tokens
from pipeline.transactions_api import build_router

log = logging.getLogger("pipeline.api")


class FeedbackItem(BaseModel):
    txn_key: str = Field(min_length=64, max_length=64)
    label: int = Field(ge=0, le=1)


def create_app(repo: Repository | None = None, scorer: Scorer | None = None, mapping=None, publisher=None, topic=None) -> FastAPI:
    local = load_settings().env != "prod"
    app = FastAPI(title="Credit Card Fraud Detection API",
                  docs_url="/docs" if local else None,
                  redoc_url="/redoc" if local else None,
                  openapi_url="/openapi.json" if local else None)
    state = {"repo": repo, "scorer": scorer, "mapping": mapping, "publisher": publisher, "topic": topic}
    limiter = RateLimiter(rate=float(__import__("os").environ.get("API_RATE_PER_SECOND", "5")),
                          burst=int(__import__("os").environ.get("API_RATE_BURST", "20")))
    auth = Authenticator(load_tokens())

    def deps():
        if state["repo"] is None:
            setup_logging()
            state["repo"] = Repository(get_engine())
            state["scorer"] = state["scorer"] or Scorer()
            state["mapping"] = state["mapping"] or load_mapping()
            state["publisher"], state["topic"] = alerts.make_publisher(load_settings().fraud_alert_topic)
        elif state["scorer"] is None:
            state["scorer"], state["mapping"] = Scorer(), state["mapping"] or load_mapping()
        return state

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    # Local transaction API (authenticated, rate limited): POST/GET /transactions, GET /fraud-alerts, PATCH /fraud-alerts/{id}
    from fastapi.exceptions import RequestValidationError
    from pipeline.transactions_api import validation_error_handler
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.include_router(build_router(deps, auth, limiter))

    @app.get("/readyz")
    def readyz():
        s = deps()
        try:
            s["repo"].ping()
        except Exception:
            raise HTTPException(503, "database unavailable")
        return {"status": "ready", "model_version": s["scorer"].version}

    async def _message_bytes(request: Request) -> tuple[bytes, dict]:
        try:
            envelope = await request.json()
            message = envelope["message"]
            return base64.b64decode(message.get("data", "")), message
        except Exception:
            raise HTTPException(400, "not a Pub/Sub push envelope")

    @app.post("/pubsub/transactions", status_code=204)
    async def push_transactions(request: Request):
        data, message = await _message_bytes(request)
        s = deps()
        source_id = "pubsub:push"
        try:
            records = decode_transactions(data)
        except ValueError as exc:
            s["repo"].record_rejects(source_id, pd.DataFrame([("undecodable_message", f"{exc} (messageId={message.get('messageId')})")],
                                                              columns=["reason", "payload"]))
            return Response(status_code=204)
        try:
            process_frame(s["repo"], s["scorer"], pd.DataFrame(records), source="pubsub", source_id=source_id, kind="pubsub",
                          mapping=s["mapping"], publisher=s["publisher"], topic=s["topic"])
        except MappingError as exc:
            s["repo"].record_rejects(source_id, pd.DataFrame([("mapping_error", str(exc))], columns=["reason", "payload"]))
        except Exception:
            log.exception("transaction message failed", extra={"event": "push_failed"})
            raise HTTPException(500, "temporary failure")        # Pub/Sub will retry
        return Response(status_code=204)

    @app.post("/pubsub/netlogs", status_code=204)
    async def push_netlogs(request: Request):
        data, _ = await _message_bytes(request)
        s = deps()
        try:
            ingest_network_payloads(s["repo"], [data])
        except Exception:
            log.exception("network log message failed", extra={"event": "netlog_push_failed"})
            raise HTTPException(500, "temporary failure")
        return Response(status_code=204)

    @app.post("/feedback")
    def feedback(items: list[FeedbackItem]):
        """Confirmed outcomes (chargebacks / analyst decisions). Enables precision and recall on live data."""
        if len(items) > 1000:
            raise HTTPException(413, "too many items")
        return {"updated": deps()["repo"].set_labels([i.model_dump() for i in items])}

    return app


app = create_app()
