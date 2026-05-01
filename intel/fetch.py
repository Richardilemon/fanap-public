"""
intel/fetch.py — FPL API fetch functions.
"""
import time

import requests

BASE_URL = "https://fantasy.premierleague.com/api"
HEADERS = {
    'User-Agent': (
        'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
        'AppleWebKit/537.36 (KHTML, like Gecko) '
        'Chrome/120.0.0.0 Safari/537.36'
    )
}
REQUEST_DELAY = 0.5


def fetch_bootstrap_data():
    """Fetch master data: players, teams, events."""
    url = f"{BASE_URL}/bootstrap-static/"
    resp = requests.get(url, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    return resp.json()


def fetch_fixtures(gw):
    """Fetch fixtures for a given gameweek."""
    time.sleep(REQUEST_DELAY)
    url = f"{BASE_URL}/fixtures/?event={gw}"
    resp = requests.get(url, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    return resp.json()


def fetch_live_gw_data(gw):
    """Fetch live/post-GW player points. Only meaningful after GW completes."""
    time.sleep(REQUEST_DELAY)
    url = f"{BASE_URL}/event/{gw}/live/"
    resp = requests.get(url, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    return resp.json()
