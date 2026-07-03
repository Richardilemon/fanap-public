"""Watchlist must survive FPL's per-season element-id recycling.

The session watchlist is current-season element ids; the DB stores durable
records keyed by the player's permanent ``code``. These tests pin the
conversion helpers that bridge the two — especially that a saved player
re-resolves to the *right* element after ids are recycled.
"""
from services.watchlist import (
    watchlist_maps as _watchlist_maps,
    session_ids_to_records as _session_ids_to_records,
    records_to_session_ids as _records_to_session_ids,
)

# Season A: Haaland(code 223094)=id 351, Salah(code 118748)=id 328.
SEASON_A = {'elements': [
    {'id': 351, 'code': 223094, 'web_name': 'Haaland'},
    {'id': 328, 'code': 118748, 'web_name': 'Salah'},
]}
# Season B: ids recycled — Haaland is now id 9, Salah id 1, and id 351 now
# belongs to a brand-new, unrelated player.
SEASON_B = {'elements': [
    {'id': 9, 'code': 223094, 'web_name': 'Haaland'},
    {'id': 1, 'code': 118748, 'web_name': 'Salah'},
    {'id': 351, 'code': 999999, 'web_name': 'NewSigning'},
]}


def test_records_survive_id_recycling():
    """A record saved in season A resolves to the correct player in season B."""
    by_id_a, _ = _watchlist_maps(SEASON_A)
    records = _session_ids_to_records([351, 328], by_id_a)
    assert records == [
        {'code': 223094, 'name': 'Haaland'},
        {'code': 118748, 'name': 'Salah'},
    ]

    by_id_b, by_code_b = _watchlist_maps(SEASON_B)
    ids = _records_to_session_ids(records, by_id_b, by_code_b)
    # Haaland -> 9, Salah -> 1 (NOT the recycled 351, which is a different player)
    assert ids == [9, 1]


def test_legacy_int_passthrough_and_drop():
    by_id, by_code = _watchlist_maps(SEASON_A)
    # 351 exists this season (kept), 777 does not (dropped).
    assert _records_to_session_ids([351, 777], by_id, by_code) == [351]


def test_unknown_id_not_recorded():
    by_id, _ = _watchlist_maps(SEASON_A)
    assert _session_ids_to_records([351, 99999], by_id) == [{'code': 223094, 'name': 'Haaland'}]


def test_dedupe_preserves_order():
    by_id, by_code = _watchlist_maps(SEASON_B)
    records = [{'code': 223094}, {'code': 118748}, {'code': 223094}]
    assert _records_to_session_ids(records, by_id, by_code) == [9, 1]


def test_mixed_legacy_and_records():
    by_id, by_code = _watchlist_maps(SEASON_B)
    mixed = [{'code': 118748}, 9]  # Salah by code, Haaland by (current) id
    assert _records_to_session_ids(mixed, by_id, by_code) == [1, 9]


def test_empty_and_none():
    by_id, by_code = _watchlist_maps({})
    assert _records_to_session_ids(None, by_id, by_code) == []
    assert _session_ids_to_records(None, by_id) == []
    assert _watchlist_maps(None) == ({}, {})
