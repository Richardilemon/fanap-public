"""
Pre-computed per-user, per-GW insight storage.
"""
import json
import logging
from decimal import Decimal
from typing import Optional

from services.db import execute, execute_write

logger = logging.getLogger(__name__)


def _json_default(value):
    """JSON encoder fallback that preserves numeric fidelity.

    Profiles come straight from psycopg2 with Decimal columns; a blanket
    str() would store them as quoted strings ('1.00'), so the fast-path read
    returns strings while the live path returns numbers. Casting Decimal ->
    float keeps the round-trip consistent (e.g. confidence_score stays usable
    in template maths). Other types (datetime, etc.) fall back to str().
    """
    if isinstance(value, Decimal):
        return float(value)
    return str(value)


def get_insight(user_id: int, gameweek: int, insight_type: str) -> Optional[dict]:
    rows = execute(
        "SELECT json_data FROM computed_insights WHERE user_id = %s AND gameweek = %s AND insight_type = %s",
        (user_id, gameweek, insight_type),
    )
    if rows:
        return rows[0]['json_data']
    return None


def store_insight(user_id: int, gameweek: int, insight_type: str, data: dict):
    execute_write(
        """
        INSERT INTO computed_insights (user_id, gameweek, insight_type, json_data)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (user_id, gameweek, insight_type)
        DO UPDATE SET json_data = EXCLUDED.json_data, computed_at = NOW()
        """,
        (user_id, gameweek, insight_type, json.dumps(data, default=_json_default)),
    )


def compute_for_user(user_id: int, gameweek: int):
    try:
        from services.manager_dna import get_dna_service
        profile = get_dna_service().get_profile(user_id)
        if profile:
            store_insight(user_id, gameweek, 'dna', profile)
    except Exception as e:
        logger.warning(f"[computed_insights] Failed for user {user_id} GW {gameweek}: {e}")
