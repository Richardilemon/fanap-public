"""
Server-side FPL JWT store.

Keeps FPL authentication tokens off the client cookie. On login, the JWT
is persisted to the DB and replaced with an opaque reference UUID in the
Flask session. On logout the DB row is deleted.

Requires the fpl_jwt_sessions table (see sql/migrations/add_fpl_jwt_sessions.sql).
"""
import os
import uuid
import logging
import psycopg2
from datetime import datetime, timedelta, timezone
from typing import Optional

logger = logging.getLogger(__name__)

_JWT_TTL_HOURS = 6


def _conn():
    url = os.getenv('DATABASE_URL')
    if not url:
        raise RuntimeError('DATABASE_URL not set')
    return psycopg2.connect(url, sslmode='require')


def store(jwt_token: str) -> str:
    """Persist a JWT and return an opaque reference UUID."""
    ref = str(uuid.uuid4())
    expires = datetime.now(timezone.utc) + timedelta(hours=_JWT_TTL_HOURS)
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO fpl_jwt_sessions (ref, jwt_token, expires_at) VALUES (%s, %s, %s)",
                (ref, jwt_token, expires),
            )
        conn.commit()
    finally:
        conn.close()
    return ref


def retrieve(ref: str) -> Optional[str]:
    """Return the JWT for *ref*, or None if not found or expired."""
    if not ref:
        return None
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT jwt_token FROM fpl_jwt_sessions WHERE ref = %s AND expires_at > NOW()",
                (ref,),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    return row[0] if row else None


def delete(ref: str) -> None:
    """Revoke a JWT session. Safe to call with None."""
    if not ref:
        return
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM fpl_jwt_sessions WHERE ref = %s", (ref,))
        conn.commit()
    finally:
        conn.close()
