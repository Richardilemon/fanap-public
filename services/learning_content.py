"""
Learning content — single source of truth for educational definitions,
onboarding steps, and stat visibility by experience level.
"""

TOOLTIP_DEFINITIONS = {
    "xg": {
        "term": "xG (Expected Goals)",
        "definition": "A stat that measures the quality of a shot. An xG of 0.3 means that shot would be scored 30% of the time. Higher xG = better scoring chances created.",
    },
    "xa": {
        "term": "xA (Expected Assists)",
        "definition": "Like xG but for passes that lead to shots. Measures how likely a pass was to result in a goal. Good for spotting playmakers who create quality chances.",
    },
    "ict_index": {
        "term": "ICT Index",
        "definition": "FPL's own influence, creativity, and threat score combined into one number. Higher ICT = more involved in attacking play. Useful for comparing players at a glance.",
    },
    "fdr": {
        "term": "FDR (Fixture Difficulty Rating)",
        "definition": "Rates upcoming opponents from 2 (easy) to 5 (very hard). Green = easy fixture, red = tough. Plan your transfers around green patches.",
    },
    "form": {
        "term": "Form",
        "definition": "Average FPL points per game over the last 30 days. A form of 8+ is excellent — it means a player is on a hot streak right now.",
    },
    "bonus_points": {
        "term": "Bonus Points",
        "definition": "Up to 3 extra points awarded to the top 3 performers each gameweek, based on the BPS (Bonus Points System). The player who performs best gets +3.",
    },
    "clean_sheet": {
        "term": "Clean Sheet",
        "definition": "When a goalkeeper or defender's team doesn't concede a goal. Goalkeepers earn 6 pts, defenders 4 pts, and midfielders 1 pt for a clean sheet.",
    },
    "chip_wildcard": {
        "term": "Wildcard Chip",
        "definition": "Lets you make unlimited free transfers for one gameweek — no points hit. You get two wildcards per season. Save it for when your squad needs a complete overhaul.",
    },
    "chip_bench_boost": {
        "term": "Bench Boost Chip",
        "definition": "Your bench players' points count in your total for one gameweek. Best used in Double Gameweeks when you have strong bench players with good fixtures.",
    },
    "chip_triple_captain": {
        "term": "Triple Captain Chip",
        "definition": "Your captain scores triple points instead of double for one gameweek. Use it on a reliable premium player in a great fixture — ideally a Double Gameweek.",
    },
    "chip_free_hit": {
        "term": "Free Hit Chip",
        "definition": "Make unlimited transfers for one gameweek, then your squad reverts to what it was. Great for Blank Gameweeks — bring in players who have a game.",
    },
    "gameweek": {
        "term": "Gameweek (GW)",
        "definition": "Each round of Premier League fixtures in FPL. There are 38 gameweeks per season. You pick your squad before each gameweek deadline.",
    },
    "free_transfer": {
        "term": "Free Transfer",
        "definition": "You get 1 free transfer per gameweek. Each additional transfer costs 4 points. Unused free transfers roll over (max 2). Think carefully before taking a hit.",
    },
    "differential": {
        "term": "Differential",
        "definition": "A player owned by fewer than ~5% of FPL managers. A differential that scores big can shoot you up the rankings — but the risk is higher if they blank.",
    },
    "ownership": {
        "term": "Ownership %",
        "definition": "The percentage of FPL managers who own a player. High ownership (template) is safe; low ownership (differential) is riskier but can separate you from rivals.",
    },
}

ONBOARDING_STEPS = [
    {
        "step": 1,
        "icon": "emoji_events",
        "title": "Welcome to FPL",
        "body": "Fantasy Premier League is a free game where you pick 15 real Premier League players and earn points based on their real-world performances — goals, assists, clean sheets, and more. The manager with the most points at the end of the season wins.",
        "cta_label": "Let's Go →",
        "cta_url": None,
    },
    {
        "step": 2,
        "icon": "group",
        "title": "Your £100m Squad",
        "body": "You have a £100m budget to build a 15-player squad: 2 goalkeepers, 5 defenders, 5 midfielders, and 3 forwards. 11 play each week, 4 sit on your bench as backup. Use the Transfer Market to scout players by price, form, and upcoming fixtures.",
        "cta_label": "Browse Transfer Market →",
        "cta_url": "/transfers",
    },
    {
        "step": 3,
        "icon": "star",
        "title": "The Captain's Armband",
        "body": "Every gameweek you pick a captain — they score double points. Pick the right captain and you can rocket up the rankings. Your vice-captain gets the armband if your captain doesn't play. Choose wisely: form, fixtures, and home advantage all matter.",
        "cta_label": "See My Team →",
        "cta_url": "/my-team",
    },
    {
        "step": 4,
        "icon": "calendar_month",
        "title": "38 Gameweeks & Deadlines",
        "body": "The season has 38 gameweeks. You must make your picks before each gameweek deadline (usually Friday or Saturday). Miss the deadline and your previous picks carry over. Check the fixture schedule to plan ahead — some weeks are tougher than others.",
        "cta_label": "Check the Fixture Schedule →",
        "cta_url": "/fixtures",
    },
    {
        "step": 5,
        "icon": "swap_horiz",
        "title": "Transfers & Point Hits",
        "body": "You get 1 free transfer per gameweek. Extra transfers cost 4 points each — called a 'hit'. Unused free transfers roll over (max 2 banked). The AI Scout can recommend the best transfers based on your squad, fixtures, and form.",
        "cta_label": "See AI Recommendations →",
        "cta_url": "/transfers/recommendations",
    },
    {
        "step": 6,
        "icon": "toll",
        "title": "Chips: Your Secret Weapons",
        "body": "You have 4 special chips to use once each season: Wildcard (unlimited free transfers), Bench Boost (bench players score too), Triple Captain (3× points for your captain), and Free Hit (one-week unlimited squad reset). Timing is everything — save them for Double Gameweeks.",
        "cta_label": "Got it, what's next? →",
        "cta_url": None,
    },
    {
        "step": 7,
        "icon": "check_circle",
        "title": "You're Ready!",
        "body": "You now know the FPL basics. Fanap gives you AI-powered insights, fixture analysis, transfer recommendations, and real-time data to help you climb the ranks. Ask the AI Scout anything — from who to captain to which transfers to make. Good luck!",
        "cta_label": "Ask AI Scout to Review My Team →",
        "cta_url": "/scout",
    },
]

# Stats visible per experience level (frozensets of stat keys)
STAT_VISIBILITY = {
    "beginner": frozenset([
        "points", "form", "price", "next_fixture", "team", "position",
        "transfers_in", "transfers_out", "ownership",
    ]),
    "intermediate": frozenset([
        "points", "form", "price", "next_fixture", "team", "position",
        "transfers_in", "transfers_out", "ownership",
        "goals_scored", "assists", "clean_sheets", "xg", "xa",
    ]),
    "advanced": frozenset([
        "points", "form", "price", "next_fixture", "team", "position",
        "transfers_in", "transfers_out", "ownership",
        "goals_scored", "assists", "clean_sheets", "xg", "xa",
        "ict_index", "influence", "creativity", "threat",
        "bonus", "bps", "minutes", "yellow_cards", "red_cards",
        "saves", "penalties_saved", "penalties_missed",
    ]),
}
