"""
Guard the computed_insights JSON boundary against type drift.

store_insight() persists psycopg2 Decimal columns as JSON. A blanket str()
fallback stored them as quoted strings ('1.00'), so the fast-path read
returned strings while the live get_profile() path returned numbers — which
broke template maths (e.g. confidence_score * 100 fell to 0). _json_default
casts Decimal -> float so the round-trip stays numeric.
"""
import json
import os
import sys
from datetime import datetime
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.computed_insights import _json_default


def test_decimal_serialized_as_number_not_string():
    payload = {'confidence_score': Decimal('1.00'), 'quick_sells_pct': Decimal('37.00')}
    restored = json.loads(json.dumps(payload, default=_json_default))
    assert restored['confidence_score'] == 1.0
    assert isinstance(restored['confidence_score'], (int, float))
    assert not isinstance(restored['confidence_score'], str)
    # Survives the template's arithmetic (was the original bug: '1.00' * 100).
    assert int(restored['confidence_score'] * 100) == 100


def test_non_decimal_types_fall_back_to_str():
    dt = datetime(2026, 6, 19, 20, 18, 48)
    restored = json.loads(json.dumps({'updated_at': dt}, default=_json_default))
    assert restored['updated_at'] == str(dt)
