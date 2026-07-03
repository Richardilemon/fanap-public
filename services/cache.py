"""
Shared cache module — Redis primary with in-memory fallback.
"""
import os
import json
import time
import logging
import threading

logger = logging.getLogger(__name__)

_redis_client = None
_redis_failed = False  # stop retrying if Redis is unavailable
_fallback: dict = {}
_fallback_times: dict = {}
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
            _redis_client.ping()  # test connection
        except Exception:
            logger.warning("Redis unavailable; using in-memory cache fallback", exc_info=True)
            _redis_client = None
            _redis_failed = True
    return _redis_client


def cached(key: str, fetch_func, ttl: int = 300):
    """Fetch from cache or call fetch_func, storing result with TTL."""
    r = _get_redis()
    if r:
        try:
            val = r.get(key)
            if val is not None:
                return json.loads(val)
            data = fetch_func()
            r.setex(key, ttl, json.dumps(data, default=str))
            return data
        except Exception:
            # fall through to in-memory
            logger.warning("Redis cache read/write failed for key %s", key, exc_info=True)

    with _lock:
        now = time.time()
        if key in _fallback and now - _fallback_times.get(key, 0) < ttl:
            return _fallback[key]
        data = fetch_func()
        _fallback[key] = data
        _fallback_times[key] = now
        return data


def invalidate(*keys: str):
    """Remove specific keys from cache."""
    r = _get_redis()
    for key in keys:
        if r:
            try:
                r.delete(key)
            except Exception:
                logger.warning("Redis delete failed for key %s", key, exc_info=True)
        with _lock:
            _fallback.pop(key, None)
            _fallback_times.pop(key, None)


def invalidate_prefix(prefix: str):
    """Remove all keys matching a prefix from cache."""
    r = _get_redis()
    if r:
        try:
            ks = r.keys(f'{prefix}*')
            if ks:
                r.delete(*ks)
        except Exception:
            logger.warning("Redis prefix invalidation failed for %s", prefix, exc_info=True)
    with _lock:
        for k in list(_fallback.keys()):
            if k.startswith(prefix):
                _fallback.pop(k, None)
                _fallback_times.pop(k, None)
