"""
Shared database connection pool.
"""
import os
import logging
import threading

from psycopg2 import pool

logger = logging.getLogger(__name__)

_pool = None
_pool_lock = threading.Lock()


def get_pool():
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                _pool = pool.ThreadedConnectionPool(
                    2, 10,
                    os.getenv('DATABASE_URL'),
                    sslmode='require',
                    connect_timeout=10,
                )
    return _pool


def execute(query: str, params=None) -> list:
    """Execute a SELECT and return list of dicts."""
    p = get_pool()
    conn = p.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(query, params)
            if cur.description:
                cols = [d[0] for d in cur.description]
                return [dict(zip(cols, row)) for row in cur.fetchall()]
            return []
    finally:
        p.putconn(conn)


def execute_write(query: str, params=None):
    """Execute an INSERT/UPDATE/DELETE with commit."""
    p = get_pool()
    conn = p.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(query, params)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        p.putconn(conn)
