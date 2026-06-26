"""
Per-player availability summary for the My Team squad chip.

Leads with FPL's official availability (`status` + `chance_of_playing_next_round`)
and enriches with a press-conference signal when one exists. Pure / no DB, so the
display logic is unit-testable; the route feeds it the already-fetched data.
"""
from typing import Dict, List, Optional

from services.name_bridge import find_element_id

_OUT_STATUS = {'i', 's', 'u'}
_OUT_SIGNALS = {'injured', 'suspended'}
_WARN_SIGNALS = {'doubt', 'rotation_risk'}

# tone -> chip styling + glyph (Material Symbols), mirroring press_conferences.html
_TONE = {
    'out':       ('bg-red-500/20 text-red-400 border-red-500/40', 'personal_injury'),
    'warn':      ('bg-yellow-400/20 text-yellow-300 border-yellow-500/40', 'help'),
    'returning': ('bg-primary/20 text-primary border-primary/40', 'check_circle'),
}


def summarize_availability(status: Optional[str], chance, signal_info: Optional[Dict]) -> Dict:
    """Collapse (FPL status, chance %, press-conf signal) into one chip payload.

    Returns {show, state, tone, label, short, pct, icon, chip_class, has_note}.
    `show` is False for fully-fit players so the pitch only flags concerns.
    """
    status = (status or 'a').lower()
    signal = (signal_info or {}).get('signal')
    try:
        pct = int(chance) if chance is not None else None
    except (TypeError, ValueError):
        pct = None

    suspended = status == 's' or signal == 'suspended'
    is_out = status in _OUT_STATUS or signal in _OUT_SIGNALS
    low_chance = pct is not None and pct < 100

    if is_out:
        state = 'out'
        label = 'Suspended' if suspended else 'Out'
        short = 'SUS' if suspended else 'OUT'
    elif signal == 'returning':
        state = 'returning'
        label = 'Returning'
        short = 'RET'
    elif status == 'd' or low_chance or signal in _WARN_SIGNALS:
        state = 'warn'
        if signal == 'rotation_risk':
            label, short = 'Rotation risk', 'ROT'
        else:
            label, short = 'Doubt', (f'{pct}%' if pct is not None else 'DBT')
    else:
        state = 'ok'

    if state == 'ok':
        return {'show': False, 'state': 'ok', 'tone': 'ok', 'label': 'Available',
                'short': '', 'pct': pct, 'icon': 'verified', 'chip_class': '',
                'has_note': False}

    chip_class, icon = _TONE[state]
    return {
        'show': True,
        'state': state,
        'tone': state,
        'label': label,
        'short': short,
        'pct': pct,
        'icon': icon,
        'chip_class': chip_class,
        'has_note': bool((signal_info or {}).get('quote')),
    }


def signals_by_element_id(signals_map: Dict[str, Dict], elements: List[Dict]) -> Dict[int, Dict]:
    """Reverse a {press_name -> signal_info} map to {element_id -> signal_info}
    via name_bridge, so the route can look up a squad player's signal by id."""
    out: Dict[int, Dict] = {}
    for press_name, info in (signals_map or {}).items():
        eid = find_element_id(press_name, elements)
        if eid is not None and eid not in out:
            out[eid] = info
    return out
