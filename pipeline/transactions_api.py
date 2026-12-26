"""Local transaction API: POST /transactions, GET /transactions, GET /fraud-alerts, and the investigation endpoint.

Every incoming transaction goes through the SAME path as every other source: validation, the card-number guard,
de-duplication, the saved model, one database transaction, and alert creation. Nothing is scored by a different route.

Security rules enforced here:
  * request bodies are strictly typed (unknown fields are rejected, not silently stored);
  * a card-number-shaped value anywhere in the body is refused with 422 and is not stored;
  * CVV / PIN / password-like keys are refused outright;
  * protected endpoints need a bearer token with the right role;
  * every endpoint is rate limited.
"""
import re
from datetime import datetime, timezone
from typing import Literal, Optional

import pandas as pd
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from pipeline import geo
from pipeline.schema import contains_pan, map_frame, load_mapping, validate_frame

FORBIDDEN_KEYS = re.compile(r"(cvv|cvc|cvn|pin|password|passwd|secret|track|magstripe|card_?number|pan)", re.I)


class TransactionIn(BaseModel):
    """One authorised transaction event. The 30 model features are required; everything else is optional."""
    model_config = ConfigDict(extra="forbid")

    transaction_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")
    timestamp: Optional[datetime] = None
    amount: float = Field(ge=0, le=10_000_000)
    time_s: float = Field(ge=0, le=1e9, description="seconds since the first transaction of the feature dataset")
    account_ref: Optional[str] = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")
    merchant_id: Optional[str] = Field(default=None, max_length=64)
    client_ip: Optional[str] = Field(default=None, max_length=45)
    features: dict[str, float] = Field(description="V1..V28 as numbers")
    city: Optional[str] = Field(default=None, max_length=120)
    state: Optional[str] = Field(default=None, max_length=120)
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)

    @field_validator("features")
    @classmethod
    def _features_complete(cls, v: dict[str, float]) -> dict[str, float]:
        expected = {f"V{i}" for i in range(1, 29)}
        unknown = set(v) - expected
        if unknown:
            raise ValueError(f"unknown feature names: {sorted(unknown)[:5]}")
        missing = expected - set(v)
        if missing:
            raise ValueError(f"missing features: {sorted(missing)[:5]}")
        for k, value in v.items():
            if value != value or value in (float("inf"), float("-inf")):   # NaN / infinity
                raise ValueError(f"{k} must be a finite number")
        return v


class TransactionOut(BaseModel):
    txn_key: str
    transaction_id: Optional[str]
    event_time: datetime
    amount: float
    fraud_probability: float
    prediction: Literal["fraud", "legitimate"]
    flagged: bool
    model_version: str
    city: Optional[str]
    latitude: Optional[float]
    longitude: Optional[float]
    location_source: Optional[str]
    is_demo: bool


class AlertStatusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["pending", "reviewed", "confirmed", "dismissed"]
    note: Optional[str] = Field(default=None, max_length=500)


def _reject_card_like(obj) -> None:
    """Walk the request and refuse card numbers and forbidden keys. Nothing is stored before this passes."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            if FORBIDDEN_KEYS.search(str(key)) and key not in ("transaction_id", "account_ref", "merchant_id"):
                raise HTTPException(422, f"The field '{key}' is not accepted: card data, CVV, PIN and passwords must never be sent here.")
            _reject_card_like(value)
    elif isinstance(obj, list):
        for item in obj:
            _reject_card_like(item)
    elif isinstance(obj, str) and contains_pan(obj):
        raise HTTPException(422, "A card-number-like value was found in the request. It has been refused and not stored.")


def _safe(value):
    """Make a value JSON-encodable. NaN and infinity are not valid JSON and would break the error response itself."""
    if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
        return str(value)
    if isinstance(value, dict):
        return {k: _safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe(v) for v in value]
    return value


async def validation_error_handler(request: Request, exc: RequestValidationError):
    """422 for invalid input, always JSON-encodable. The framework echoes the rejected input back, and a NaN in that
    echo previously made the error response fail with a 500."""
    errors = [{"loc": list(e.get("loc", [])), "msg": str(e.get("msg", "invalid")), "type": str(e.get("type", "value_error"))}
              for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": _safe(errors)})


def build_router(deps, auth, limiter) -> APIRouter:
    """`deps` returns the application state ({"repo", "scorer", "mapping", ...}); it is the same function create_app uses,
    passed in explicitly so the router never has to import the module that imports it. `auth` is a
    pipeline.security.Authenticator and `limiter` a pipeline.security.RateLimiter."""
    router = APIRouter()
    _deps = deps

    @router.post("/transactions", status_code=201)
    async def submit_transaction(body: TransactionIn, request: Request):
        limiter.check(request)
        auth.authenticate(request, minimum="writer")
        _reject_card_like(await request.json())
        s = _deps()
        when = body.timestamp or datetime.now(timezone.utc)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        raw = {"transaction_id": body.transaction_id, "timestamp": when.isoformat(),
               "account_id": body.account_ref, "merchant_id": body.merchant_id, "ip": body.client_ip,
               "Time": body.time_s, "Amount": body.amount, **body.features}
        frame = pd.DataFrame([raw])
        mapped = map_frame(frame, s["mapping"])
        validated = validate_frame(mapped, s["mapping"], source="api", allow_old=False)
        if len(validated.rejects):
            s["repo"].record_rejects("api", validated.rejects)
            raise HTTPException(422, "The transaction failed validation: " + validated.rejects.iloc[0]["reason"])
        valid = validated.valid
        scored = valid.join(s["scorer"].score(valid))
        if body.city and body.latitude is not None and body.longitude is not None:
            loc = geo.authorized_location(body.city, body.state or "", body.latitude, body.longitude)
            scored["city"], scored["state"] = loc.city, loc.state
            scored["latitude"], scored["longitude"] = loc.latitude, loc.longitude
            scored["location_source"], scored["is_demo"] = geo.LOCATION_AUTHORIZED, False
        else:
            scored["location_source"], scored["is_demo"] = None, False
        result = s["repo"].ingest_batch(scored, model_version=s["scorer"].version, threshold=s["scorer"].threshold,
                                        source_id="api:transactions", kind="api")
        probability = float(scored.loc[0, "fraud_probability"])
        flagged = bool(scored.loc[0, "flagged"])
        return {"stored": result.inserted == 1, "duplicate": result.duplicates == 1,
                "transaction_id": body.transaction_id, "txn_key": valid.loc[0, "txn_key"],
                "fraud_probability": round(probability, 6), "prediction": "fraud" if flagged else "legitimate",
                "flagged": flagged, "model_version": s["scorer"].version}

    @router.get("/transactions")
    def list_transactions(request: Request, limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0, le=100_000),
                          flagged: Optional[bool] = None, is_demo: Optional[bool] = None):
        limiter.check(request)
        auth.authenticate(request, minimum="reader")
        s = _deps()
        clauses, params = [], {"n": limit, "o": offset}
        if flagged is not None:
            clauses.append("flagged = :flagged"); params["flagged"] = flagged
        if is_demo is not None:
            clauses.append("is_demo = :is_demo"); params["is_demo"] = is_demo
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        import sqlalchemy as sa
        with s["repo"].engine.connect() as c:
            rows = c.execute(sa.text(
                "SELECT txn_key, external_id, event_time, amount::float8 AS amount, fraud_probability, flagged, model_version, "
                "city, latitude, longitude, location_source, is_demo FROM transactions " + where +
                " ORDER BY event_time DESC, id DESC LIMIT :n OFFSET :o"), params).mappings().all()
        return {"items": [_to_out(r) for r in rows], "limit": limit, "offset": offset}

    @router.get("/fraud-alerts")
    def list_alerts(request: Request, status: Optional[str] = Query(None, pattern="^(pending|reviewed|confirmed|dismissed)$"),
                    limit: int = Query(50, ge=1, le=500)):
        limiter.check(request)
        auth.authenticate(request, minimum="reader")
        s = _deps()
        import sqlalchemy as sa
        where = "WHERE f.status = :st" if status else ""
        with s["repo"].engine.connect() as c:
            rows = c.execute(sa.text(
                "SELECT f.id AS alert_id, t.external_id AS transaction_id, t.txn_key, t.amount::float8 AS amount, "
                "t.city, t.latitude, t.longitude, t.is_demo, t.event_time AS detected_at, f.probability, f.severity, "
                "f.status, f.network_denies, f.assigned_to, f.reviewed_by, f.updated_at FROM fraud_flags f "
                "JOIN transactions t ON t.id = f.txn_id " + where + " ORDER BY f.created_at DESC, f.id DESC LIMIT :n"),
                {"st": status, "n": limit}).mappings().all()
        return {"items": [dict(r) for r in rows]}

    @router.patch("/fraud-alerts/{alert_id}")
    async def update_alert(alert_id: int, body: AlertStatusIn, request: Request):
        """Change an alert's investigation status. Records who did it and why in alert_actions (audit trail)."""
        limiter.check(request)
        principal = auth.authenticate(request, minimum="admin")
        import sqlalchemy as sa
        s = _deps()
        with s["repo"].engine.begin() as c:
            current = c.execute(sa.text("SELECT status FROM fraud_flags WHERE id = :i FOR UPDATE"), {"i": alert_id}).scalar()
            if current is None:
                raise HTTPException(404, "No alert with that id.")
            c.execute(sa.text("UPDATE fraud_flags SET status = :s, reviewed_at = now(), reviewed_by = :a, notes = COALESCE(:n, notes), "
                              "updated_at = now() WHERE id = :i"),
                      {"s": body.status, "a": f"token:{principal.token_id}", "n": body.note, "i": alert_id})
            c.execute(sa.text("INSERT INTO alert_actions (flag_id, action, from_status, to_status, actor, note) "
                              "VALUES (:i, :act, :f, :t, :a, :n)"),
                      {"i": alert_id, "act": _action_for(body.status), "f": current, "t": body.status,
                       "a": f"token:{principal.token_id}", "n": body.note})
        return {"alert_id": alert_id, "status": body.status}

    @router.get("/fraud-alerts/{alert_id}/history")
    def alert_history(alert_id: int, request: Request):
        """Previous review decisions for one alert, newest first: who, when, from/to status and the note."""
        limiter.check(request)
        auth.authenticate(request, minimum="reader")
        s = _deps()
        import sqlalchemy as sa
        with s["repo"].engine.connect() as c:
            exists = c.execute(sa.text("SELECT 1 FROM fraud_flags WHERE id = :i"), {"i": alert_id}).first()
            if exists is None:
                raise HTTPException(404, "No alert with that id.")
            rows = c.execute(sa.text(
                "SELECT action, from_status, to_status, actor, note, created_at FROM alert_actions "
                "WHERE flag_id = :i ORDER BY created_at DESC, id DESC LIMIT 200"), {"i": alert_id}).mappings().all()
        return {"alert_id": alert_id, "decisions": [dict(r) for r in rows]}

    return router


def _action_for(status: str) -> str:
    return {"pending": "reopen", "reviewed": "review", "confirmed": "confirm", "dismissed": "dismiss"}[status]


def _to_out(r) -> dict:
    prob = float(r["fraud_probability"])
    return {"txn_key": r["txn_key"], "transaction_id": r["external_id"], "event_time": r["event_time"],
            "amount": float(r["amount"]), "fraud_probability": round(prob, 6),
            "prediction": "fraud" if r["flagged"] else "legitimate", "flagged": bool(r["flagged"]),
            "model_version": r["model_version"], "city": r["city"], "latitude": r["latitude"],
            "longitude": r["longitude"], "location_source": r["location_source"], "is_demo": bool(r["is_demo"])}
