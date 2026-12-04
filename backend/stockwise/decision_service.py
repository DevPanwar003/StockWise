"""Decision persistence and expiration shared by the dashboard and inbox."""
from datetime import timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from .alert_api import lock_workspace
from .db import timestamp
from .decision_models import Decision, DecisionEvent

TTL = timedelta(hours=24)


def write(engine, operation):
    with engine.connect() as connection:
        if connection.dialect.name == "postgresql":
            connection = connection.execution_options(isolation_level="SERIALIZABLE")
        for _ in range(4):
            try:
                with Session(bind=connection) as session, session.begin():
                    lock_workspace(session)
                    return operation(session)
            except DBAPIError as error:
                if getattr(error.orig, "sqlstate", None) != "40001":
                    raise
    raise HTTPException(409, "Concurrent evidence changes prevented verification. Retry the request.")


def pending_count(session, version, product, store, now):
    query = select(func.count()).select_from(Decision).where(
        Decision.version == version, Decision.status == "pending", Decision.expires_at > now)
    if product is not None:
        query = query.where(Decision.product == product)
    if store is not None:
        query = query.where(Decision.store == store)
    return session.scalar(query)


def expired(row, now):
    return row.status == "pending" and row.expires_at.replace(tzinfo=row.expires_at.tzinfo or timezone.utc) <= now


def render(row, now):
    return {"id": row.id, "status": "expired" if expired(row, now) else row.status,
            "revision": row.revision, "created_at": timestamp(row.created_at), "expires_at": timestamp(row.expires_at),
            **row.evidence}


def replay(session, key, fingerprint):
    event = session.scalar(select(DecisionEvent).where(DecisionEvent.request_key == key))
    if event is None:
        return None
    if event.request_hash != fingerprint:
        raise HTTPException(409, "This idempotency key already belongs to a different request.")
    return event.response


def record(session, row, status, now, reason, key=None, fingerprint=None):
    row.status = status
    payload = render(row, now)
    session.add(DecisionEvent(decision_id=row.id, status=status, created_at=now, reason=reason,
                              request_key=key, request_hash=fingerprint, response=payload if key else None))
    return payload
