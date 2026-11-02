#!/usr/bin/env python3
"""Fanap — FPL 26/27 season BRAND BUZZ campaign visuals.
Product-led (Fanap is THE tool), not player-led. Message: how much of your week
was luck, and your calls head-to-head with fanap's model; its own public record
is the proof (docs/model_decisions.md D1).

Renders into static/marketing/. Needs the Liberation Sans and DejaVu Sans Mono
fonts visible to fontconfig, or cairo silently falls back to another face."""
import base64, os, cairosvg

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(SRC, "static", "marketing")
os.makedirs(OUT, exist_ok=True)

with open(f"{SRC}/static/images/logo.png", "rb") as f:
    LOGO = base64.b64encode(f.read()).decode()

# Brand tokens
BG0, BG1 = "#0a0f0e", "#121918"
PANEL = "#1a2422"
TEAL, TEAL2, TEAL_D = "#22756c", "#2a8f84", "#1a5c55"
GREEN = "#00ff87"
YEL = "#f5c518"
RED = "#ff1751"
TEXT = "#f0f4f3"
MUTE = "#9ca8a6"
FH = "Liberation Sans"
FM = "DejaVu Sans Mono"
URL = "fanap.sbs"

def defs(w, h):
    return f'''
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="{BG1}"/><stop offset="1" stop-color="{BG0}"/>
    </linearGradient>
    <radialGradient id="glow" cx="0.82" cy="0.08" r="0.95">
      <stop offset="0" stop-color="{TEAL}" stop-opacity="0.34"/>
      <stop offset="0.5" stop-color="{TEAL}" stop-opacity="0.07"/>
      <stop offset="1" stop-color="{TEAL}" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="grn" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0" stop-color="{GREEN}"/><stop offset="1" stop-color="{TEAL2}"/>
    </linearGradient>
    <clipPath id="logoclip"><rect x="0" y="0" width="120" height="120" rx="26"/></clipPath>
  </defs>'''

def bg(w, h):
    lines = "".join(
        f'<line x1="{x}" y1="0" x2="{x-h*0.4}" y2="{h}" stroke="{TEAL}" stroke-opacity="0.05" stroke-width="2"/>'
        for x in range(0, w + int(h*0.4), 120))
    return f'<rect width="{w}" height="{h}" fill="url(#bg)"/><g>{lines}</g>' \
           f'<rect width="{w}" height="{h}" fill="url(#glow)"/>'

def logo_badge(x, y, scale=1.0, wordmark=True):
    s = 120 * scale
    g = f'<g transform="translate({x},{y}) scale({scale})">' \
        f'<image x="0" y="0" width="120" height="120" clip-path="url(#logoclip)" ' \
        f'xlink:href="data:image/png;base64,{LOGO}"/></g>'
    if wordmark:
        g += f'<text x="{x+s+22}" y="{y+s*0.66}" font-family="{FH}" font-weight="bold" ' \
             f'font-size="{int(46*scale)}" fill="{TEXT}" letter-spacing="1">fanap</text>'
    return g

# ---- feature icons (simple stroke art) ----------------------------------
def icon(kind, x, y, s=64, col=GREEN):
    sw = max(3, s*0.07)
    g = f'<g transform="translate({x},{y})" fill="none" stroke="{col}" ' \
        f'stroke-width="{sw}" stroke-linecap="round" stroke-linejoin="round">'
    if kind == "score":   # gauge arc + needle
        g += f'<path d="M {s*0.12} {s*0.78} A {s*0.4} {s*0.4} 0 1 1 {s*0.88} {s*0.78}"/>'
        g += f'<line x1="{s*0.5}" y1="{s*0.62}" x2="{s*0.7}" y2="{s*0.34}"/>'
        g += f'<circle cx="{s*0.5}" cy="{s*0.62}" r="{s*0.06}" fill="{col}" stroke="none"/>'
    elif kind == "scout":  # chat bubble + spark
        g += f'<path d="M {s*0.1} {s*0.18} h {s*0.66} a {s*0.08} {s*0.08} 0 0 1 {s*0.08} {s*0.08} ' \
             f'v {s*0.38} a {s*0.08} {s*0.08} 0 0 1 -{s*0.08} {s*0.08} h -{s*0.4} ' \
             f'l -{s*0.18} {s*0.16} v -{s*0.16} h -{s*0.08} a {s*0.08} {s*0.08} 0 0 1 -{s*0.08} -{s*0.08} ' \
             f'v -{s*0.38} a {s*0.08} {s*0.08} 0 0 1 {s*0.08} -{s*0.08} z"/>'
        g += f'<line x1="{s*0.42}" y1="{s*0.24}" x2="{s*0.42}" y2="{s*0.46}"/>'
        g += f'<line x1="{s*0.31}" y1="{s*0.35}" x2="{s*0.53}" y2="{s*0.35}"/>'
    elif kind == "dna":    # double helix
        g += f'<path d="M {s*0.3} {s*0.12} C {s*0.7} {s*0.32}, {s*0.3} {s*0.5}, {s*0.7} {s*0.7} ' \
             f'C {s*0.3} {s*0.88}, {s*0.7} {s*0.88}, {s*0.7} {s*0.88}" />'
        g += f'<path d="M {s*0.7} {s*0.12} C {s*0.3} {s*0.32}, {s*0.7} {s*0.5}, {s*0.3} {s*0.7} ' \
             f'C {s*0.7} {s*0.88}, {s*0.3} {s*0.88}, {s*0.3} {s*0.88}" />'
        for yy in (0.26, 0.5, 0.74):
            g += f'<line x1="{s*0.34}" y1="{s*yy}" x2="{s*0.66}" y2="{s*yy}"/>'
    elif kind == "rival":  # two opposing chevrons (VS)
        g += f'<path d="M {s*0.12} {s*0.2} L {s*0.4} {s*0.5} L {s*0.12} {s*0.8}"/>'
        g += f'<path d="M {s*0.88} {s*0.2} L {s*0.6} {s*0.5} L {s*0.88} {s*0.8}"/>'
        g += f'<line x1="{s*0.5}" y1="{s*0.22}" x2="{s*0.5}" y2="{s*0.78}" stroke-dasharray="{s*0.06} {s*0.08}"/>'
    elif kind == "mic":    # microphone
        g += f'<rect x="{s*0.36}" y="{s*0.12}" width="{s*0.28}" height="{s*0.42}" rx="{s*0.14}"/>'
        g += f'<path d="M {s*0.24} {s*0.46} a {s*0.26} {s*0.26} 0 0 0 {s*0.52} 0"/>'
        g += f'<line x1="{s*0.5}" y1="{s*0.72}" x2="{s*0.5}" y2="{s*0.88}"/>'
        g += f'<line x1="{s*0.34}" y1="{s*0.88}" x2="{s*0.66}" y2="{s*0.88}"/>'
    elif kind == "check":  # public scorecard tick
        g += f'<circle cx="{s*0.5}" cy="{s*0.5}" r="{s*0.38}"/>'
        g += f'<path d="M {s*0.32} {s*0.52} L {s*0.45} {s*0.65} L {s*0.7} {s*0.38}"/>'
    elif kind == "target": # decision quality target
        g += f'<circle cx="{s*0.5}" cy="{s*0.5}" r="{s*0.36}"/>'
        g += f'<circle cx="{s*0.5}" cy="{s*0.5}" r="{s*0.18}"/>'
        g += f'<circle cx="{s*0.5}" cy="{s*0.5}" r="{s*0.04}" fill="{col}" stroke="none"/>'
    g += '</g>'
    return g

def svg_wrap(w, h, body):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'viewBox="0 0 {w} {h}" width="{w}" height="{h}">{defs(w,h)}{bg(w,h)}{body}</svg>')

def render(name, w, h, body):
    svg = svg_wrap(w, h, body)
    with open(f"{OUT}/{name}.svg", "w") as f:
        f.write(svg)
    cairosvg.svg2png(bytestring=svg.encode(), write_to=f"{OUT}/{name}.png",
                     output_width=w, output_height=h)
    print("rendered", name, f"{w}x{h}")

# ---------------------------------------------------------------------------
# 1. MANIFESTO — 1080x1080 (X + IG feed)
# ---------------------------------------------------------------------------
def manifesto_square():
    w = h = 1080
    b = logo_badge(72, 64, 0.62, True)
    b += f'<text x="{w-72}" y="118" text-anchor="end" font-family="{FH}" font-weight="bold" ' \
         f'font-size="28" fill="{GREEN}" letter-spacing="5">FPL 26/27</text>'
    b += f'<text x="68" y="470" font-family="{FH}" font-weight="bold" font-size="150" ' \
         f'fill="{TEXT}" letter-spacing="-3">Good, or</text>'
    b += f'<text x="68" y="612" font-family="{FH}" font-weight="bold" font-size="150" ' \
         f'fill="{GREEN}" letter-spacing="-3">lucky?</text>'
    sub = ["Points don’t tell you how much",
           "was luck. Fanap shows you, and puts",
           "your calls head-to-head with our model."]
    yy = 712
    for ln in sub:
        b += f'<text x="72" y="{yy}" font-family="{FH}" font-size="42" fill="{MUTE}">{ln}</text>'
        yy += 58
    # CTA pill
    b += f'<rect x="72" y="930" width="560" height="92" rx="46" fill="url(#grn)"/>'
    b += f'<text x="352" y="988" text-anchor="middle" font-family="{FH}" font-weight="bold" ' \
         f'font-size="38" fill="{BG0}">Grade my team free →</text>'
    b += f'<text x="{w-72}" y="1000" text-anchor="end" font-family="{FH}" font-size="30" ' \
         f'fill="{MUTE}">{URL}</text>'
    render("01_manifesto_square_1080", w, h, b)

# ---------------------------------------------------------------------------
# 2. MANIFESTO — 1080x1920 (Stories / Reels)
# ---------------------------------------------------------------------------
def manifesto_story():
    w, h = 1080, 1920
    b = logo_badge(72, 120, 0.72, True)
    b += f'<text x="72" y="430" font-family="{FH}" font-weight="bold" font-size="34" ' \
         f'fill="{GREEN}" letter-spacing="6">FPL 26/27</text>'
    b += f'<text x="68" y="640" font-family="{FH}" font-weight="bold" font-size="180" ' \
         f'fill="{TEXT}" letter-spacing="-4">Good, or</text>'
    b += f'<text x="68" y="820" font-family="{FH}" font-weight="bold" font-size="180" ' \
         f'fill="{GREEN}" letter-spacing="-4">lucky?</text>'
    sub = ["Points don’t tell you",
           "how much was luck.",
           "Fanap shows you, and puts",
           "your captain and transfer",
           "calls head-to-head with",
           "our model. Graded in public."]
    yy = 980
    for ln in sub:
        b += f'<text x="72" y="{yy}" font-family="{FH}" font-size="48" fill="{MUTE}">{ln}</text>'
        yy += 70
    b += f'<rect x="72" y="1560" width="700" height="118" rx="59" fill="url(#grn)"/>'
    b += f'<text x="422" y="1635" text-anchor="middle" font-family="{FH}" font-weight="bold" ' \
         f'font-size="46" fill="{BG0}">Grade my team free →</text>'
    b += f'<text x="72" y="1760" font-family="{FH}" font-size="40" fill="{MUTE}">{URL}</text>'
    render("02_manifesto_story_1080x1920", w, h, b)

# ---------------------------------------------------------------------------
# 3. FEATURE SHOWCASE — 1600x900 (X landscape / why-Fanap)
# ---------------------------------------------------------------------------
def features_landscape():
    w, h = 1600, 900
    b = logo_badge(64, 56, 0.6, True)
    b += f'<text x="{w-64}" y="104" text-anchor="end" font-family="{FH}" font-weight="bold" ' \
         f'font-size="26" fill="{GREEN}" letter-spacing="4">FPL 26/27</text>'
    b += f'<text x="64" y="248" font-family="{FH}" font-weight="bold" font-size="74" ' \
         f'fill="{TEXT}" letter-spacing="-1">Good manager, or just lucky?</text>'
    b += f'<text x="66" y="300" font-family="{FH}" font-size="32" fill="{MUTE}">' \
         f'Your luck, and your calls against our model. Ours graded in public.</text>'
    feats = [
        ("target", "Decision Quality", "A 0–100 read on every transfer"),
        ("dna", "Manager DNA", "Know your decision-making style"),
        ("check", "Public Scorecard", "Every prediction we make, graded in public"),
        ("score", "Fanap Score", "Grade your squad A+ → F in one tap"),
        ("rival", "Rival Mode", "A plan to beat your mini-league rival"),
        ("mic", "Press Conferences", "Team-news signals before the deadline"),
    ]
    colw, rowh = 488, 168
    x0, y0 = 64, 360
    for i, (ic, nm, desc) in enumerate(feats):
        cx = x0 + (i % 3) * (colw + 12)
        cy = y0 + (i // 3) * (rowh + 18)
        b += f'<rect x="{cx}" y="{cy}" width="{colw}" height="{rowh}" rx="18" ' \
             f'fill="{PANEL}" fill-opacity="0.7" stroke="{TEAL_D}" stroke-width="1.5"/>'
        b += icon(ic, cx+26, cy+30, 64, GREEN)
        b += f'<text x="{cx+110}" y="{cy+66}" font-family="{FH}" font-weight="bold" ' \
             f'font-size="34" fill="{TEXT}">{nm}</text>'
        # wrap desc to 2 lines if needed
        words = desc.split()
        l1, l2 = "", ""
        for wd in words:
            if len(l1) < 24: l1 += wd + " "
            else: l2 += wd + " "
        b += f'<text x="{cx+110}" y="{cy+104}" font-family="{FH}" font-size="25" ' \
             f'fill="{MUTE}">{l1.strip()}</text>'
        if l2:
            b += f'<text x="{cx+110}" y="{cy+134}" font-family="{FH}" font-size="25" ' \
                 f'fill="{MUTE}">{l2.strip()}</text>'
    b += f'<text x="{w-64}" y="868" text-anchor="end" font-family="{FH}" font-size="28" ' \
         f'fill="{MUTE}">Free to start · {URL}</text>'
    render("03_features_landscape_1600x900", w, h, b)

# ---------------------------------------------------------------------------
# 4. FANAP SCORE HOOK — 1080x1080 (buzz / curiosity driver)
# ---------------------------------------------------------------------------
def score_square():
    w = h = 1080
    b = logo_badge(72, 64, 0.62, True)
    b += f'<text x="{w-72}" y="118" text-anchor="end" font-family="{FH}" font-weight="bold" ' \
         f'font-size="28" fill="{GREEN}" letter-spacing="5">FPL 26/27</text>'
    # big gauge
    cx, cy, r = 540, 470, 230
    import math
    b += f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{PANEL}" stroke-width="34"/>'
    # arc ~78% sweep
    start = math.radians(135); end = math.radians(135 + 0.82*360 - 90)
    # simpler: draw 270deg track and 82% green arc
    def arc(frac, col, sw):
        a0 = -225; a1 = -225 + 270*frac
        import math as m
        x0 = cx + r*m.cos(m.radians(a0)); y0 = cy + r*m.sin(m.radians(a0))
        x1 = cx + r*m.cos(m.radians(a1)); y1 = cy + r*m.sin(m.radians(a1))
        large = 1 if (270*frac) > 180 else 0
        return f'<path d="M {x0:.1f} {y0:.1f} A {r} {r} 0 {large} 1 {x1:.1f} {y1:.1f}" ' \
               f'fill="none" stroke="{col}" stroke-width="{sw}" stroke-linecap="round"/>'
    b += arc(1.0, PANEL, 34)
    b += arc(0.84, GREEN, 34)
    b += f'<text x="{cx}" y="{cy+30}" text-anchor="middle" font-family="{FH}" font-weight="bold" ' \
         f'font-size="180" fill="{TEXT}">A+</text>'
    b += f'<text x="{cx}" y="{cy+110}" text-anchor="middle" font-family="{FM}" ' \
         f'font-size="40" fill="{MUTE}">FANAP SCORE</text>'
    b += f'<text x="{cx}" y="848" text-anchor="middle" font-family="{FH}" font-weight="bold" ' \
         f'font-size="64" fill="{TEXT}">What’s your team’s score?</text>'
    b += f'<text x="{cx}" y="908" text-anchor="middle" font-family="{FH}" font-size="36" ' \
         f'fill="{MUTE}">Connect your squad. Get graded in seconds.</text>'
    b += f'<rect x="290" y="956" width="500" height="86" rx="43" fill="url(#grn)"/>'
    b += f'<text x="540" y="1010" text-anchor="middle" font-family="{FH}" font-weight="bold" ' \
         f'font-size="36" fill="{BG0}">Check yours free →</text>'
    render("04_fanap_score_square_1080", w, h, b)

# ---------------------------------------------------------------------------
# 5. LANDING HERO / OG — 1200x630
# ---------------------------------------------------------------------------
def hero_og():
    w, h = 1200, 630
    b = logo_badge(56, 48, 0.55, True)
    b += f'<text x="56" y="232" font-family="{FH}" font-weight="bold" font-size="72" ' \
         f'fill="{TEXT}" letter-spacing="-1">Good manager,</text>'
    b += f'<text x="56" y="312" font-family="{FH}" font-weight="bold" font-size="72" ' \
         f'fill="{GREEN}" letter-spacing="-1">or just lucky?</text>'
    b += f'<text x="58" y="376" font-family="{FH}" font-size="30" fill="{MUTE}">' \
         f'See how much of your week was luck, and who was</text>'
    b += f'<text x="58" y="418" font-family="{FH}" font-size="30" fill="{MUTE}">' \
         f'right when you went against our model.</text>'
    b += f'<rect x="56" y="486" width="360" height="74" rx="37" fill="url(#grn)"/>'
    b += f'<text x="236" y="534" text-anchor="middle" font-family="{FH}" font-weight="bold" ' \
         f'font-size="30" fill="{BG0}">Start free →</text>'
    b += f'<text x="440" y="534" font-family="{FH}" font-size="26" fill="{MUTE}">{URL}</text>'
    render("05_hero_og_1200x630", w, h, b)

# ---------------------------------------------------------------------------
# 6. WIDE BANNER — 1920x480 (Reddit / YouTube / community)
# ---------------------------------------------------------------------------
def banner_wide():
    w, h = 1920, 480
    b = logo_badge(90, 180, 0.95, False)
    b += f'<text x="340" y="208" font-family="{FH}" font-weight="bold" font-size="76" ' \
         f'fill="{TEXT}" letter-spacing="-1">Good manager,</text>'
    b += f'<text x="340" y="298" font-family="{FH}" font-weight="bold" font-size="76" ' \
         f'fill="{GREEN}" letter-spacing="-1">or just lucky?</text>'
    b += f'<text x="344" y="358" font-family="{FH}" font-size="32" fill="{MUTE}">' \
         f'Decision Quality · Manager DNA · Public Scorecard · Rival Mode · {URL}</text>'
    # icon motif right
    for i, ic in enumerate(("target", "dna", "check")):
        b += icon(ic, 1540 + i*120, 200, 80, GREEN)
    render("06_banner_wide_1920x480", w, h, b)

for fn in (manifesto_square, manifesto_story, features_landscape,
           score_square, hero_og, banner_wide):
    fn()
print("DONE ->", OUT)
