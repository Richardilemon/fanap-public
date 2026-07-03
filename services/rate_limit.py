"""
Lightweight rate limiter — Redis-backed with in-memory fallback.

Usage:
    from services.rate_limit import check_rate_limit

    allowed, retry_after = check_rate_limit(
        bucket='fpl_login_ip', identifier=client_ip,
        limit=20, window_sec=60
    )
    if not allowed:
        return jsonify({'error': 'Too many requests'}), 429
"""
import os
import time
import logging
import threading
from typing import Tuple

logger = logging.getLogger(__name__)

_redis_client = None
_redis_failed = False
_mem: dict = {}
_lock = threading.Lock()


def _get_redis():
    global _redis_client, _redis_failed
    if _redis_failed:
        return None
    if _redis_client is None and os.getenv('REDIS_URL'):
        try:
            import redis
            _redis_client = redis.from_url(
                os.getenv('REDIS_URL'),
                decode_responses=True,
                socket_connect_timeout=2,
                socket_timeout=2,
            )
            _redis_client.ping()
        except Exception:
            logger.warning("Redis unavailable; rate limiting falls back to per-process memory", exc_info=True)
            _redis_client = None
            _redis_failed = True
    return _redis_client


def check_rate_limit(
    bucket: str,
    identifier: str,
    limit: int,
    window_sec: int,
) -> Tuple[bool, int]:
    """
    Fixed-window counter: allows up to `limit` requests per `window_sec`.
    Returns (allowed, retry_after_seconds).
    retry_after is 0 when allowed.
    """
    if not identifier:
        identifier = 'anon'
    key = f"rl:{bucket}:{identifier}:{window_sec}"
    r = _get_redis()
    if r:
        try:
            pipe = r.pipeline()
            pipe.incr(key, 1)
            pipe.ttl(key)
            current, ttl = pipe.execute()
            if ttl < 0:
                r.expire(key, window_sec)
                ttl = window_sec
            if current > limit:
                return False, max(int(ttl), 1)
            return True, 0
        except Exception:
            logger.warning("Redis rate-limit check failed for %s; using in-memory fallback", bucket, exc_info=True)

    with _lock:
        now = time.time()
        entry = _mem.get(key)
        if not entry or entry['reset'] <= now:
            _mem[key] = {'count': 1, 'reset': now + window_sec}
            return True, 0
        entry['count'] += 1
        if entry['count'] > limit:
            return False, max(int(entry['reset'] - now), 1)
        return True, 0


def enforce(bucket: str, identifier: str, windows):
    """
    Convenience: check multiple windows (e.g. [(5, 60), (15, 3600)]).
    Returns (allowed, retry_after). First failing window wins.
    """
    worst_retry = 0
    for limit, window_sec in windows:
        allowed, retry = check_rate_limit(bucket, identifier, limit, window_sec)
        if not allowed:
            worst_retry = max(worst_retry, retry)
    return (worst_retry == 0), worst_retry
