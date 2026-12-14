"""Free-transfer calculation (FPL rules since 2024-25).

Rules replayed here:
- A team gets 1 free transfer (FT) for the GW after its first GW.
- Each GW, unused FTs roll over and 1 more is added, capped at 5.
- Playing a Wildcard or Free Hit keeps banked FTs (they are not spent) and
  the usual +1 still arrives for the next GW.

Regression: between a GW finishing and the next deadline, the public picks
endpoint 404s for the next GW and the old code fell back to a hard-coded 1,
and its look-back logic could never exceed 2.
"""
from scripts.fpl_api_client import FPLAPIClient

TEAM_ID = 123

# A real 2026-27 team's transfers per GW, GW1-14 (no chips). Correct answer
# for GW15 is 5 FTs.
REAL_TRANSFERS = [0, 0, 2, 1, 0, 0, 2, 1, 2, 0, 1, 0, 0, 0]


def _bootstrap(finished_through, next_gw):
    events = []
    for gw in range(1, 39):
        events.append({
            'id': gw,
            'finished': gw <= finished_through,
            'is_current': gw == finished_through,
            'is_next': gw == next_gw,
        })
    return {'events': events}


def _history(transfers, chips=(), start_gw=1, costs=None):
    costs = costs or {}
    return {
        'current': [
            {'event': start_gw + i, 'event_transfers': t,
             'event_transfers_cost': costs.get(start_gw + i, 0)}
            for i, t in enumerate(transfers)
        ],
        'chips': [{'name': n, 'event': e} for n, e in chips],
    }


def _client(monkeypatch, bootstrap, history, my_team=None, jwt=None):
    c = FPLAPIClient()
    c.jwt_token = jwt
    monkeypatch.setattr(c, 'get_bootstrap_static', lambda: bootstrap)
    monkeypatch.setattr(c, 'get_team_history', lambda team_id: history)
    monkeypatch.setattr(c, 'get_my_team', lambda team_id=None: my_team)

    def no_picks(*a, **k):  # next-GW picks 404 before the deadline
        return None
    monkeypatch.setattr(c, 'get_team_picks', no_picks)
    return c


def test_real_history_before_deadline_gives_five(monkeypatch):
    c = _client(monkeypatch, _bootstrap(14, 15), _history(REAL_TRANSFERS))
    ft = c.get_free_transfers(TEAM_ID)
    assert ft['free_transfers'] == 5
    assert ft['remaining_transfers'] == 5
    assert ft['transfers_made_this_gw'] == 0


def test_cap_is_five_not_more(monkeypatch):
    # Never transfer for 10 GWs: would be 10 uncapped.
    c = _client(monkeypatch, _bootstrap(10, 11), _history([0] * 10))
    assert c.get_free_transfers(TEAM_ID)['free_transfers'] == 5


def test_hit_resets_to_one(monkeypatch):
    # GW2: 1 FT, makes 3 transfers (-8) -> GW3 gets 1.
    c = _client(monkeypatch, _bootstrap(2, 3),
                _history([0, 3], costs={2: 8}))
    assert c.get_free_transfers(TEAM_ID)['free_transfers'] == 1


def test_wildcard_keeps_banked_transfers(monkeypatch):
    # GW2-4 bank to 4 FTs at GW5; wildcard in GW5 with 9 transfers
    # keeps the 4 and adds 1 -> 5 at GW6.
    c = _client(monkeypatch, _bootstrap(5, 6),
                _history([0, 0, 0, 0, 9], chips=[('wildcard', 5)]))
    assert c.get_free_transfers(TEAM_ID)['free_transfers'] == 5


def test_late_starter_gets_one_after_first_gw(monkeypatch):
    # Joined in GW10; GW11 is their first GW with a single FT.
    c = _client(monkeypatch, _bootstrap(10, 11),
                _history([0], start_gw=10))
    assert c.get_free_transfers(TEAM_ID)['free_transfers'] == 1


def test_in_progress_gw_counts_transfers_already_made(monkeypatch):
    # GW15 deadline passed (is_current, not finished). History already has
    # GW15 with 2 transfers made out of the 5 available.
    bootstrap = _bootstrap(14, 16)
    for e in bootstrap['events']:
        e['is_current'] = e['id'] == 15
    c = _client(monkeypatch, bootstrap, _history(REAL_TRANSFERS + [2]))
    ft = c.get_free_transfers(TEAM_ID)
    assert ft['free_transfers'] == 5
    assert ft['transfers_made_this_gw'] == 2
    assert ft['remaining_transfers'] == 3


def test_authenticated_my_team_limit_wins(monkeypatch):
    # FPL's own figure (covers one-off top-ups the replay can't know about).
    my_team = {'transfers': {'limit': 3, 'made': 1, 'status': 'cost'}}
    c = _client(monkeypatch, _bootstrap(14, 15), _history(REAL_TRANSFERS),
                my_team=my_team, jwt='token')
    ft = c.get_free_transfers(TEAM_ID)
    assert ft['free_transfers'] == 3
    assert ft['remaining_transfers'] == 2
    assert ft['transfers_made_this_gw'] == 1


def test_my_team_ignored_when_not_logged_in(monkeypatch):
    my_team = {'transfers': {'limit': 3, 'made': 0}}
    c = _client(monkeypatch, _bootstrap(14, 15), _history(REAL_TRANSFERS),
                my_team=my_team, jwt=None)
    assert c.get_free_transfers(TEAM_ID)['free_transfers'] == 5
