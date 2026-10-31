"""
Shareable brand cards — wraps existing FANAP analytics in 1200x630 PNG cards.

No new analytics: each builder takes a plain display payload (computed by the
authoritative source in routes/share.py) and draws an SVG, rendered to PNG via
cairosvg. The brand SVG vocabulary (tokens, gradient bg, logo badge, glyphs) is
ported from scripts/gen_visuals.py, which produced the static/marketing assets.

Cards are minted into signed, self-contained tokens (sign_payload / load_token)
so the public render endpoint never re-computes from attacker input — that keeps
premium gating intact while letting OG/Twitter crawlers fetch the image anon.
"""
import base64
import logging
import math
import os
from typing import Dict

from flask import current_app
from itsdangerous import BadSignature, URLSafeSerializer

# --- brand tokens (match scripts/gen_visuals.py + base.html tailwind config) ---
BG0, BG1 = "#0a0f0e", "#121918"
PANEL = "#1a2422"
TEAL, TEAL2, TEAL_D = "#22756c", "#2a8f84", "#1a5c55"
GREEN = "#00ff87"
YEL = "#f5c518"
RED = "#ff1751"
TEXT = "#f0f4f3"
MUTE = "#9ca8a6"
FH = "Liberation Sans"      # fonts cairosvg resolves without bundling web fonts
FM = "DejaVu Sans Mono"
URL = "fanap.sbs"

W, H = 1200, 630            # OG / twitter summary_large_image canvas

_TOKEN_SALT = "share-card"

# Logo loaded once (base64) from the repo's static asset.
_LOGO_PATH = os.path.join(os.path.dirname(__file__), "..", "static", "images", "logo.png")
try:
    with open(_LOGO_PATH, "rb") as _f:
        _LOGO_B64 = base64.b64encode(_f.read()).decode()
except OSError:
    logging.getLogger(__name__).warning("share-card logo asset missing at %s", _LOGO_PATH)
    _LOGO_B64 = ""


# --------------------------------------------------------------------------- #
# signed tokens
# --------------------------------------------------------------------------- #
def _serializer() -> URLSafeSerializer:
    return URLSafeSerializer(current_app.secret_key, salt=_TOKEN_SALT)


def sign_payload(payload: Dict) -> str:
    return _serializer().dumps(payload)


def load_token(token: str):
    """Return the payload dict, or None if the token is missing/tampered."""
    if not token:
        return None
    try:
        return _serializer().loads(token)
    except BadSignature:
        return None


# --------------------------------------------------------------------------- #
# brand SVG primitives (ported from scripts/gen_visuals.py)
# --------------------------------------------------------------------------- #
def _defs() -> str:
    return f'''<defs>
      <linearGradient id="bg" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0" stop-color="{BG1}"/><stop offset="1" stop-color="{BG0}"/>
      </linearGradient>
      <radialGradient id="glow" cx="0.82" cy="0.08" r="0.95">
        <stop offset="0" stop-color="{TEAL}" stop-opacity="0.34"/>
        <stop offset="0.5" stop-color="{TEAL}" stop-opacity="0.07"/>
        <stop offset="1" stop-color="{TEAL}" stop-opacity="0"/>
      </radialGradient>
      <clipPath id="logoclip"><rect x="0" y="0" width="120" height="120" rx="26"/></clipPath>
    </defs>'''


def _bg() -> str:
    lines = "".join(
        f'<line x1="{x}" y1="0" x2="{x - H * 0.4}" y2="{H}" stroke="{TEAL}" '
        f'stroke-opacity="0.05" stroke-width="2"/>'
        for x in range(0, W + int(H * 0.4), 120)
    )
    return (f'<rect width="{W}" height="{H}" fill="url(#bg)"/><g>{lines}</g>'
            f'<rect width="{W}" height="{H}" fill="url(#glow)"/>')


def _logo_badge(x: int, y: int, scale: float = 0.5) -> str:
    s = 120 * scale
    g = (f'<g transform="translate({x},{y}) scale({scale})">'
         f'<image x="0" y="0" width="120" height="120" clip-path="url(#logoclip)" '
         f'xlink:href="data:image/png;base64,{_LOGO_B64}"/></g>') if _LOGO_B64 else ''
    g += (f'<text x="{x + s + 18}" y="{y + s * 0.66}" font-family="{FH}" '
          f'font-weight="bold" font-size="{int(46 * scale)}" fill="{TEXT}" '
          f'letter-spacing="1">fanap</text>')
    return g


def _icon(kind: str, x: float, y: float, s: float = 64, col: str = GREEN) -> str:
    sw = max(3, s * 0.07)
    g = (f'<g transform="translate({x},{y})" fill="none" stroke="{col}" '
         f'stroke-width="{sw}" stroke-linecap="round" stroke-linejoin="round">')
    if kind == "dna":
        # Two sine strands 180deg out of phase (they cross) + rungs = double helix.
        cx, amp = s * 0.5, s * 0.22
        y0, y1 = s * 0.10, s * 0.90
        period = (y1 - y0) / 1.5            # 1.5 waves over the height
        steps = 28

        def _strand(phase):
            pts = []
            for i in range(steps + 1):
                yy = y0 + (y1 - y0) * i / steps
                xx = cx + amp * math.sin(2 * math.pi * (yy - y0) / period + phase)
                pts.append(f'{xx:.1f} {yy:.1f}')
            return f'<path d="M {" L ".join(pts)}"/>'

        g += _strand(0) + _strand(math.pi)
        for k in range(1, 6):              # rungs at evenly spaced heights
            yy = y0 + (y1 - y0) * k / 6
            x1 = cx + amp * math.sin(2 * math.pi * (yy - y0) / period)
            x2 = cx + amp * math.sin(2 * math.pi * (yy - y0) / period + math.pi)
            g += f'<line x1="{x1:.1f}" y1="{yy:.1f}" x2="{x2:.1f}" y2="{yy:.1f}"/>'
    elif kind == "rival":
        g += f'<path d="M {s*0.12} {s*0.2} L {s*0.4} {s*0.5} L {s*0.12} {s*0.8}"/>'
        g += f'<path d="M {s*0.88} {s*0.2} L {s*0.6} {s*0.5} L {s*0.88} {s*0.8}"/>'
        g += (f'<line x1="{s*0.5}" y1="{s*0.22}" x2="{s*0.5}" y2="{s*0.78}" '
              f'stroke-dasharray="{s*0.06} {s*0.08}"/>')
    elif kind == "target":
        g += f'<circle cx="{s*0.5}" cy="{s*0.5}" r="{s*0.36}"/>'
        g += f'<circle cx="{s*0.5}" cy="{s*0.5}" r="{s*0.18}"/>'
        g += f'<circle cx="{s*0.5}" cy="{s*0.5}" r="{s*0.04}" fill="{col}" stroke="none"/>'
    g += '</g>'
    return g


def _arc(cx: float, cy: float, r: float, frac: float, col: str, sw: float) -> str:
    a0, a1 = -225, -225 + 270 * max(0.0, min(1.0, frac))
    x0 = cx + r * math.cos(math.radians(a0))
    y0 = cy + r * math.sin(math.radians(a0))
    x1 = cx + r * math.cos(math.radians(a1))
    y1 = cy + r * math.sin(math.radians(a1))
    large = 1 if (270 * frac) > 180 else 0
    return (f'<path d="M {x0:.1f} {y0:.1f} A {r} {r} 0 {large} 1 {x1:.1f} {y1:.1f}" '
            f'fill="none" stroke="{col}" stroke-width="{sw}" stroke-linecap="round"/>')


def _esc(text) -> str:
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _grade_color(pct: float) -> str:
    if pct >= 80:
        return GREEN
    if pct >= 60:
        return TEAL2
    if pct >= 40:
        return YEL
    return RED


def _tag(label: str) -> str:
    return (f'<text x="{W-64}" y="104" text-anchor="end" font-family="{FH}" '
            f'font-weight="bold" font-size="26" fill="{GREEN}" '
            f'letter-spacing="4">{_esc(label)}</text>')


def _footer(tagline: str = "") -> str:
    out = (f'<text x="{W-64}" y="{H-44}" text-anchor="end" font-family="{FM}" '
           f'font-size="30" fill="{MUTE}">{URL}</text>')
    if tagline:
        out += (f'<text x="64" y="{H-44}" font-family="{FH}" font-size="28" '
                f'fill="{MUTE}">{_esc(tagline)}</text>')
    return out


def _stat_row(stats, y: float = 470) -> str:
    """Lay out 2-4 (label, value) stat cells across the width."""
    n = len(stats)
    cellw = (W - 128) / n
    out = ""
    for i, (label, value) in enumerate(stats):
        cx = 64 + cellw * i + cellw / 2
        out += (f'<text x="{cx:.0f}" y="{y}" text-anchor="middle" font-family="{FH}" '
                f'font-weight="bold" font-size="56" fill="{TEXT}">{_esc(value)}</text>')
        out += (f'<text x="{cx:.0f}" y="{y+40}" text-anchor="middle" font-family="{FM}" '
                f'font-size="24" fill="{MUTE}">{_esc(label)}</text>')
    return out


def _wrap(body: str) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" '
            f'xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'viewBox="0 0 {W} {H}" width="{W}" height="{H}">'
            f'{_defs()}{_bg()}{_logo_badge(56, 48)}{body}</svg>')


# --------------------------------------------------------------------------- #
# card builders  (payload dict -> SVG string)
# --------------------------------------------------------------------------- #
def fanap_score_card(p: Dict) -> str:
    score = int(p.get("score", 0))
    grade = str(p.get("grade", "—"))
    col = _grade_color(score)
    cx, cy, r = 320, 300, 150
    b = _tag("FANAP SCORE")
    b += _arc(cx, cy, r, 1.0, PANEL, 26)
    b += _arc(cx, cy, r, score / 100.0, col, 26)
    b += (f'<text x="{cx}" y="{cy+30}" text-anchor="middle" font-family="{FH}" '
          f'font-weight="bold" font-size="130" fill="{TEXT}">{_esc(grade)}</text>')
    b += (f'<text x="{cx}" y="{cy+92}" text-anchor="middle" font-family="{FM}" '
          f'font-size="30" fill="{MUTE}">{score}/100</text>')
    b += (f'<text x="560" y="250" font-family="{FH}" font-weight="bold" font-size="58" '
          f'fill="{TEXT}">My squad scored</text>')
    b += (f'<text x="560" y="318" font-family="{FH}" font-weight="bold" font-size="58" '
          f'fill="{col}">{_esc(grade)} on FANAP.</text>')
    b += _stat_row([
        ("xP / GW", round(float(p.get("xp_per_gw", 0)), 1)),
        ("Premiums", p.get("num_premiums", 0)),
        ("Differentials", p.get("differential_count", 0)),
        ("Free transfers", p.get("free_transfers", 0)),
    ])
    b += _footer("Grade your squad free")
    return _wrap(b)


def dna_card(p: Dict) -> str:
    name = str(p.get("archetype_name", "Unknown"))
    tagline = str(p.get("tagline", ""))
    b = _tag("MANAGER DNA")
    b += _icon("dna", 96, 200, 150, GREEN)
    b += (f'<text x="300" y="250" font-family="{FH}" font-size="40" '
          f'fill="{MUTE}">My Manager DNA is</text>')
    b += (f'<text x="300" y="340" font-family="{FH}" font-weight="bold" font-size="92" '
          f'fill="{GREEN}">{_esc(name)}</text>')
    if tagline:
        b += (f'<text x="300" y="392" font-family="{FH}" font-size="34" '
              f'fill="{MUTE}">{_esc(tagline)}</text>')
    b += _stat_row([
        ("Confidence", f'{int(round(float(p.get("confidence", 0)) * 100))}%'),
        ("Patience", p.get("patience_class", "—")),
        ("Quick-sell", f'{int(round(float(p.get("quick_sells_pct", 0))))}%'),
    ])
    b += _footer("What's yours?")
    return _wrap(b)


def captain_card(p: Dict) -> str:
    winner = str(p.get("winner_name", "—"))
    win_pct = int(round(float(p.get("winner_win_pct", 0))))
    b = _tag("CAPTAIN PICK")
    b += (f'<text x="{W//2}" y="210" text-anchor="middle" font-family="{FH}" '
          f'font-size="40" fill="{MUTE}">Monte Carlo says captain</text>')
    b += (f'<text x="{W//2}" y="318" text-anchor="middle" font-family="{FH}" '
          f'font-weight="bold" font-size="104" fill="{GREEN}">{_esc(winner)}</text>')
    b += (f'<text x="{W//2}" y="382" text-anchor="middle" font-family="{FH}" '
          f'font-size="36" fill="{TEXT}">{win_pct}% to outscore the alternative</text>')
    b += _stat_row([
        (f'{_esc(p.get("a_name", "A"))}', f'{int(round(float(p.get("a_win_pct", 0))))}%'),
        (f'{_esc(p.get("b_name", "B"))}', f'{int(round(float(p.get("b_win_pct", 0))))}%'),
        ("Exp. captain pts", round(float(p.get("winner_exp_pts", 0)), 1)),
        ("Haul chance", f'{int(round(float(p.get("winner_haul", 0)) * 100))}%'),
    ])
    b += _footer("10,000 simulations")
    return _wrap(b)


def decision_quality_card(p: Dict) -> str:
    dqa = int(round(float(p.get("avg_score", 0))))
    col = _grade_color(dqa)
    b = _tag("DECISION QUALITY")
    b += _icon("target", 120, 200, 150, col)
    b += (f'<text x="320" y="250" font-family="{FH}" font-size="40" '
          f'fill="{MUTE}">My decision quality</text>')
    b += (f'<text x="320" y="356" font-family="{FH}" font-weight="bold" font-size="120" '
          f'fill="{col}">{dqa}<tspan font-size="56" fill="{MUTE}">/100</tspan></text>')
    b += _stat_row([
        ("Decisions", p.get("total_decisions", 0)),
        ("Patience", p.get("patience_class", "—")),
        ("Quick-sell", f'{int(round(float(p.get("quick_sells_pct", 0))))}%'),
    ])
    b += _footer("Graded on process, not luck")
    return _wrap(b)


def track_record_card(p: Dict) -> str:
    """Public audit hero — season prediction accuracy ('we show you when we're wrong')."""
    mae = float(p.get("mae", 0) or 0)
    bias = float(p.get("bias", 0) or 0)
    first_gw, last_gw = p.get("first_gw"), p.get("last_gw")
    gw_range = f'{first_gw}–{last_gw}' if first_gw and last_gw else str(p.get("gw_count", "—"))
    if bias > 0.3:
        bias_label = f'+{bias:.1f} over'
    elif bias < -0.3:
        bias_label = f'{bias:.1f} under'
    else:
        bias_label = 'balanced'
    b = _tag("TRACK RECORD")
    b += _icon("target", 120, 200, 150, GREEN)
    b += (f'<text x="320" y="250" font-family="{FH}" font-size="40" '
          f'fill="{MUTE}">Our prediction accuracy</text>')
    b += (f'<text x="320" y="356" font-family="{FH}" font-weight="bold" font-size="120" '
          f'fill="{GREEN}">{mae:.1f}<tspan font-size="48" fill="{MUTE}"> pts avg miss</tspan></text>')
    b += _stat_row([
        ("Predictions", f'{int(p.get("sample_size", 0)):,}'),
        ("Gameweeks", f'GW{gw_range}'),
        ("Bias", bias_label),
    ])
    b += _footer("We show you when we're wrong")
    return _wrap(b)


def recap_card(p: Dict) -> str:
    """Post-GW recap — how the model's captain call actually did."""
    gw = p.get("gameweek", "")
    name = str(p.get("captain_name", "—"))
    pts = int(round(float(p.get("actual_points", 0) or 0)))
    good = "good outcome" in str(p.get("verdict", "")).lower()
    col = GREEN if good else RED
    b = _tag(f"GW{gw} RECAP")
    b += (f'<text x="64" y="250" font-family="{FH}" font-size="40" '
          f'fill="{MUTE}">Our GW{gw} captain call</text>')
    b += (f'<text x="64" y="350" font-family="{FH}" font-weight="bold" font-size="104" '
          f'fill="{col}">{_esc(name)} · {pts} pts</text>')
    b += _stat_row([
        ("Verdict", "Hit" if good else "Miss"),
        ("Returned", f'{pts} pts'),
        ("Season MAE", f'{float(p.get("season_mae", 0) or 0):.1f}'),
    ])
    b += _footer("Graded, not cherry-picked")
    return _wrap(b)


def squad_card(p: Dict) -> str:
    """GW1 squad builder — formation + total xP hero, key picks as stats."""
    formation = str(p.get("formation", "—"))
    total_xp = float(p.get("total_xp", 0) or 0)
    mode = str(p.get("mode", "template")).title()
    b = _tag("GW1 SQUAD")
    b += (f'<text x="64" y="230" font-family="{FH}" font-size="40" '
          f'fill="{MUTE}">My optimal GW1 squad ({mode})</text>')
    b += (f'<text x="64" y="340" font-family="{FH}" font-weight="bold" font-size="100" '
          f'fill="{GREEN}">{_esc(formation)} <tspan fill="{TEXT}">· {total_xp:.1f} pts</tspan></text>')
    b += _stat_row([
        ("Spent", f'£{float(p.get("total_cost", 0) or 0):.1f}m'),
        ("Captain", p.get("captain_name", "—")),
        ("Avg owned", f'{float(p.get("avg_ownership", 0) or 0):.0f}%'),
    ])
    b += _footer("Build yours free")
    return _wrap(b)


def _luck_color(label: str) -> str:
    return {'Very lucky': GREEN, 'Lucky': GREEN, 'About fair': TEAL2, 'Unlucky': YEL}.get(label, RED)


def _signed(v: float, unit: str) -> str:
    return f'{"+" if v >= 0 else "−"}{abs(v):.1f} {unit}'


def _short(name: str, n: int = 18) -> str:
    return name if len(name) <= n else name[:n - 1] + "…"


def report_card_card(p: Dict) -> str:
    """Report card: one manager's gameweek luck, and their calls against fanap's."""
    gw = p.get("gameweek", "")
    res, summ = p.get("result") or {}, p.get("summary") or {}
    names = p.get("names") or {}
    team = str(p.get("team_name", ""))
    team = team if len(team) <= 28 else team[:27] + "…"
    label = summ.get("luck", "—")
    b = _tag(f"GW{gw} REPORT CARD")
    b += (f'<text x="64" y="200" font-family="{FM}" font-size="28" fill="{MUTE}">'
          f'Luck</text>')
    b += (f'<text x="64" y="300" font-family="{FH}" font-weight="bold" font-size="96" '
          f'fill="{_luck_color(label)}">{_esc(label)}</text>')
    b += (f'<text x="64" y="360" font-family="{FH}" font-size="40" fill="{TEXT}">'
          f'{_esc(_signed(float(res.get("luck_pts") or 0), "pts"))} vs expected</text>')
    if summ.get("calls"):
        h2h = f'You {summ.get("you", 0)}–{summ.get("fanap", 0)} fanap'
        b += (f'<text x="64" y="440" font-family="{FH}" font-weight="bold" font-size="52" '
              f'fill="{TEXT}">{_esc(h2h)}</text>')
    else:
        b += (f'<text x="64" y="440" font-family="{FH}" font-size="40" '
              f'fill="{TEXT}">You and fanap agreed on every call</text>')
    cap = res.get("captain")
    if cap:
        mine = _short(names.get(str(cap["element"]), "—"))
        ours = _short(names.get(str(cap["best_element"]), "—"))
        agreed = cap.get("element") == cap.get("best_element")
        line = f"Captain: {mine}" + ("  ·  fanap agreed" if agreed else f"  ·  fanap: {ours}")
        b += (f'<text x="64" y="500" font-family="{FH}" font-size="34" '
              f'fill="{MUTE}">{_esc(line)}</text>')
    if p.get("reconstructed"):
        b += (f'<text x="{W-64}" y="540" text-anchor="end" font-family="{FM}" font-size="24" '
              f'fill="{MUTE}">xP rebuilt after the fact</text>')
    b += (f'<text x="{W-64}" y="{H-44}" text-anchor="end" font-family="{FM}" '
          f'font-size="30" fill="{MUTE}">{URL}/report-card</text>')
    b += (f'<text x="64" y="{H-44}" font-family="{FH}" font-size="28" '
          f'fill="{MUTE}">{_esc(team)}</text>')
    return _wrap(b)


CARD_BUILDERS = {
    "fanap-score": fanap_score_card,
    "dna": dna_card,
    "captain": captain_card,
    "decision-quality": decision_quality_card,
    "track-record": track_record_card,
    "recap": recap_card,
    "squad": squad_card,
    "report-card": report_card_card,
}


def build_svg(ctype: str, payload: Dict) -> str:
    builder = CARD_BUILDERS.get(ctype)
    if not builder:
        raise ValueError(f"unknown card type: {ctype}")
    return builder(payload)


def render_png(svg: str) -> bytes:
    """Render an SVG string to PNG bytes. Imports cairosvg lazily so the module
    (and the SVG builders / tests) load even where Cairo isn't installed."""
    import cairosvg
    return cairosvg.svg2png(bytestring=svg.encode(), output_width=W, output_height=H)
