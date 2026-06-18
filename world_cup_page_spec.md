---
name: /world-cup — FPL Watch List Page Spec
description: Minimal World Cup page for Fanap that bridges World Cup buzz to FPL 26/27 planning
---

# `/world-cup` — World Cup FPL Watch List

## Goal

A single page that answers: **"Which World Cup stars are worth picking for FPL 26/27?"**

No live World Cup data needed. All data already exists in the Fanap DB (last season PL stats, FDR, Fanap Score components). The page is a filtered/curated view of existing data, framed around the World Cup.

---

## Route

```
GET /world-cup
```

No auth required. Fully public — this is an acquisition page.

---

## Page Structure

### Header

```
World Cup 2026 — FPL Watch List
Which Premier League stars are worth targeting for next season?
[Subtitle: The Premier League players at the World Cup who matter for FPL 26/27, ranked by last season's output.]
```

### Filter bar (simple, no JS required — form GET)

```
Position: [All] [GKP] [DEF] [MID] [FWD]
Nation: [All] [England] [France] [Norway] [Portugal] [Germany] [Brazil] [Spain] [Sweden] [Other]
Sort by: [Fanap Rating ▼] [Last Season Goals] [Last Season xG] [Price]
```

### Player cards table

Columns:

| Player | Club | Country | WC Group | Last Season PL Goals | Last Season xG | FPL Price | Early Fixtures (GW1–6 FDR avg) | Fanap Rating |
|--------|------|---------|----------|----------------------|----------------|-----------|-------------------------------|--------------|

- **Fanap Rating**: reuse existing Fanap Score logic components (squad strength contribution) — label it "Fanap WC Rating" or just "Rating" with a tooltip explanation
- **Early Fixtures**: average FDR for GW1–6 (already in DB) — colour coded green/amber/red
- **WC Group**: static data, hardcode from known draw
- Flag emoji next to country name

### Player card click → existing `/analysis/player?name=X`

No new detail page needed. Link out to existing player research.

---

## Data

### Static data to hardcode (WC-specific)

A Python dict/list in the route handler:

```python
WORLD_CUP_PL_PLAYERS = [
    # (name, country, wc_group)
    ("Erling Haaland",    "Norway",   "I"),
    ("Viktor Gyökeres",   "Sweden",   "F"),
    ("Florian Wirtz",     "Germany",  "E"),
    ("Bruno Fernandes",   "Portugal", "K"),
    ("Rayan Cherki",      "France",   "I"),
    ("Martin Ødegaard",   "Norway",   "I"),
    ("William Saliba",    "France",   "I"),
    ("Igor Thiago",       "Brazil",   "C"),
    # England
    ("Bukayo Saka",       "England",  "L"),
    ("Jude Bellingham",   "England",  "L"),
    ("Harry Kane",        "England",  "L"),
    ("Declan Rice",       "England",  "L"),
    ("Eberechi Eze",      "England",  "L"),
    ("Ollie Watkins",     "England",  "L"),
    ("Anthony Gordon",    "England",  "L"),
    ("Kobbie Mainoo",     "England",  "L"),
    ("Morgan Rogers",     "England",  "L"),
    ("Noni Madueke",      "England",  "L"),
    # Add more as needed
]
```

Pull their PL stats from DB as normal. Join on `players.name` or `players.fpl_id`.

### DB queries needed (all already exist in services)

- `get_player_stats(player_name)` — goals, assists, xG, xA, price → `fpl_data.py`
- `get_fixture_difficulty_matrix()` — FDR for early GWs → `fpl_data.py`
- No new queries needed.

---

## Implementation Steps

1. Add `world_cup_page_spec.md` to `routes/` as `world_cup.py` blueprint
2. Register blueprint in `flask_app.py`
3. Create `templates/world_cup.html` — adapt structure from `analysis1.html` (discovery page, similar card layout)
4. Hardcode `WORLD_CUP_PL_PLAYERS` list in route handler
5. Query DB for each player's stats (batch query, not N+1)
6. Render table with filter form (pure server-side, no JS required)

**Estimated dev time: 1 day**

---

## SEO / Meta

```html
<title>World Cup 2026 FPL Watch List | Fanap</title>
<meta name="description" content="Which World Cup 2026 stars are worth targeting for FPL 26/27? Fanap's data-backed watch list of Premier League players at the tournament.">
```

This page will rank for searches like "World Cup FPL targets 2026" and "FPL 26/27 World Cup players" — high intent, low competition window.

---

## CTA (conversion)

Below the table:

```
Want personalised recommendations for YOUR squad?
→ [Connect your FPL team — it's free]
```

For connected users: swap CTA to Scout ("Ask Fanap who to target based on your current squad").

---

## Content to drive traffic to this page

See `world_cup_content.md` for tweets and Reddit post.
