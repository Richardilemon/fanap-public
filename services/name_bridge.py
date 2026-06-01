"""
Shared name-matching utility for bridging external player references
(press_conf service, penalty_takers table, etc.) to FPL bootstrap elements.

Historical bug fixed here: the original token-overlap pattern matched on
ANY shared token, which caused 'Bruno G.' (Guimarães) press_conf signals
to match 'Bruno Fernandes' via the shared 'bruno' first-name token. The
A.1 historical backtest showed this single bug accounted for the entire
negative captain_score validation delta at GW30.

Match priority (most specific → most permissive):
  1. Exact web_name match (the FPL fpl_news source IS web_name)
  2. Exact full_name match (BBC/Guardian sources tend to use full names)
  3. Surname-anchored fallback: last token of press_name (>2 chars)
     appears in web_name or full_name tokens — guards against first-name
     collisions while still catching abbreviations like 'Bruno G.' →
     'Bruno Guimarães'.
"""
from typing import Dict, List, Optional


def press_name_matches_element(press_name: str, element: Dict) -> bool:
    """True if `press_name` plausibly refers to this bootstrap element."""
    pn = (press_name or '').lower().strip()
    if not pn:
        return False
    pn_norm = pn.replace('.', '')

    web_name = (element.get('web_name') or '').lower().strip()
    full = f"{element.get('first_name', '')} {element.get('second_name', '')}".lower().strip()
    web_norm = web_name.replace('.', '')
    full_norm = full.replace('.', '')

    # 1. Exact web_name
    if pn == web_name or pn_norm == web_norm:
        return True
    # 2. Exact full_name
    if pn == full or pn_norm == full_norm:
        return True
    # 3. Surname-anchored — last token must be specific (>2 chars, skips initials)
    tokens = pn.split()
    if len(tokens) >= 2:
        last_token = tokens[-1].replace('.', '')
        if len(last_token) > 2:
            if last_token in web_norm.split() or last_token in full_norm.split():
                return True
    return False


def find_element_id(press_name: str, elements: List[Dict]) -> Optional[int]:
    """Forward lookup: press_name → element_id. Returns the first match."""
    for e in elements:
        if press_name_matches_element(press_name, e):
            return e.get('id')
    return None
