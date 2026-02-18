# Fanap — Fantasy Premier League Analytics

Fanap is an FPL analytics platform that helps managers make data-driven decisions through advanced statistics, AI-powered advice, and behavioral insights.

![Dashboard screenshot](docs/screenshot.png)

---

## Features

| Feature | Route | Description |
|---------|-------|-------------|
| **Dashboard** | `/dashboard` | Real-time GW stats, top performers, team summary |
| **League Leaders** | `/league-leaders` | Top scorers, assisters, and team stats with charts |
| **Fixtures** | `/fixtures` | Color-coded FDR matrix for planning transfers |
| **Discovery** | `/analysis/discovery` | Hidden gems: undervalued players by ownership |
| **Player Compare** | `/analysis/compare` | Side-by-side stats and fixture comparison |
| **Player Research** | `/analysis/player` | Deep-dive: form, xG/xA, predicted points |
| **Transfer Market** | `/transfers` | Rankings, differentials, transfer risers/fallers |
| **My Team** | `/my-team` | Squad view, Fanap Score, chip tracking |
| **Scout** | `/scout` | AI conversational assistant for FPL advice |
| **Rival Mode** | `/rival` | Head-to-head squad comparison and H2H strategy |
| **Manager DNA** | `/manager-dna` | Behavioral profiling and decision history |

---

## Getting Started

### Prerequisites

- Python 3.9+
- PostgreSQL database ([Neon](https://neon.tech) recommended)
- FPL account (optional — required for My Team, Rival Mode, Manager DNA)

### Installation

```bash
git clone https://github.com/yourusername/fanap.git
cd fanap
pip install -r requirements.txt
cp .env.example .env
# Fill in your values in .env
```

### Environment Variables

```bash
DATABASE_URL=postgresql://user:password@host/database?sslmode=require
FLASK_SECRET_KEY=your-secret-key

# Optional — enables AI Scout
ANTHROPIC_API_KEY=sk-ant-...
```

### Run

```bash
python flask_app.py
# Open http://localhost:5001
```

---

## Architecture

Built with **Flask**, **PostgreSQL**, **TailwindCSS**, and **Claude AI**.

| Layer | Details |
|-------|---------|
| **Backend** | Flask, SQLAlchemy |
| **Database** | PostgreSQL (players, fixtures, GW stats, ownership snapshots) |
| **Data source** | FPL Public API + internal DB for historical data |
| **AI** | Claude (Anthropic) for Scout; algorithmic fallback for common queries |
| **Caching** | In-memory, 1–5 min TTL depending on data freshness needs |

Key services: `fpl_data.py`, `team_scoring.py`, `analytics.py`, `rival.py`, `manager_dna.py`

---

## Fanap Score

A proprietary 0–100 team quality score, available at `/api/team-score`:

| Component | Weight |
|-----------|--------|
| Squad Strength (xG/xA, form, fixtures) | 40% |
| Structure (budget efficiency, bench quality) | 25% |
| Flexibility (free transfers, bank balance) | 20% |
| Risk (injuries, rotation, stacking) | 15% |

Grades: **A+** (90+) → **F** (<50)

---

## Testing

```bash
pytest tests/ -v
pytest tests/ --cov=services
```

---

## Contributing

1. Fork and create a branch: `git checkout -b feature/your-feature`
2. Commit and push, then open a Pull Request

---

## License

For personal/educational use. FPL data is owned by the Premier League.
