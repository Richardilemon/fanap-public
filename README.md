# Fanap — Fantasy Premier League Analytics

Fanap is a freemium FPL analytics platform that helps managers make data-driven decisions through advanced statistics, AI coaching, and behavioural insights. The free tier covers the core analytics workflow; **Premium** ($2/mo or $22/yr, free trial included) unlocks deeper signals — Press Conferences, Decision Quality, Manager DNA, Rival Mode, and unlimited Scout — see [`/pricing`](https://fanap.onrender.com/pricing).

---

## Features

Grouped by area; tier indicates what's gated behind Premium today.

| Area | Feature | Route | Tier |
|---|---|---|---|
| **Core analytics** | Dashboard | `/dashboard` | Free |
| | League Leaders + live PL table | `/league-leaders` | Free |
| | Fixtures (FDR matrix) | `/fixtures` | Free |
| | Discovery (hidden gems) | `/analysis/discovery` | Free |
| | Player Compare | `/analysis/compare` | Free |
| | Player Research | `/analysis/player` | Free |
| | Captain Compare | `/captain-compare` | Free |
| | Transfer Market | `/transfers` | Free |
| **My team** | My Team (squad, Fanap Score) | `/my-team` | Free (FPL login) |
| | Watchlist | `/watchlist/*` | Free |
| | GW Recap (personalised) | `/gw-recap` | Free |
| | Decision Quality | `/my-team/decisions` | Premium |
| **AI & signals** | AI Scout (chat assistant) | `/scout` | Free (limited) / Premium (unlimited) |
| | Press Conferences / Team News | `/press-conferences` | Premium |
| | Rival Mode (H2H strategy) | `/rival` | Premium |
| | Manager DNA (behavioural profile) | `/manager-dna` | Premium |
| **Account** | Onboarding (3 skill levels) | `/onboard` | Free |
| | Pricing & checkout | `/pricing` | Free |
| | Settings & profile | `/settings`, `/profile` | Free |
| **Integrations** | Telegram bot | `/telegram/webhook` | — |
| | Intel pipeline trigger | `/api/intel/trigger` | Admin |
| | Admin dashboard | `/admin/*` | Admin |

---

## Getting Started

### Prerequisites

- Python 3.12
- PostgreSQL database ([Neon](https://neon.tech) recommended)
- FPL account (optional — required for My Team, Rival Mode, Manager DNA, Decision Quality)

### Installation

```bash
cd fanap
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.lock -r requirements-dev.txt
cp .env.example .env
# Fill in your values in .env
```

Deploys install from `requirements.lock` (pinned). After editing
`requirements.txt`, regenerate it with:

```bash
uv pip compile --universal --python-version 3.12 requirements.txt -o requirements.lock
```

### Environment Variables

**Required:**

```bash
DATABASE_URL=postgresql://user:password@host/database?sslmode=require
FLASK_SECRET_KEY=<long random string>          # session signing
```

**AI providers** (at least one required for Scout):

```bash
ANTHROPIC_API_KEY=sk-ant-...                    # preferred — Claude
OPENAI_API_KEY=sk-...                           # fallback
```

**Payments** (required for Premium / LemonSqueezy checkout):

```bash
LEMONSQUEEZY_API_KEY=...
LEMONSQUEEZY_STORE_ID=...
LEMONSQUEEZY_WEBHOOK_SECRET=...
```

**Admin & integrations** (optional):

```bash
ADMIN_SECRET_KEY=<long random string>           # gates /admin/* routes
TELEGRAM_BOT_TOKEN=...                          # enables Telegram bot
TELEGRAM_CHAT_ID=...                            # default chat for bot replies
SENTRY_DSN=...                                  # error monitoring
```

**Dev-only:**

```bash
FLASK_ENV=development                           # set to "production" in prod
FLASK_DEBUG=1                                   # opt-in debug mode
FLASK_HOST=127.0.0.1                            # bind host
PORT=5001                                       # bind port
```

### Run

**Local dev:**

```bash
python flask_app.py
# Open http://localhost:5001
```

**Production (Render or similar):**

```bash
gunicorn flask_app:app -c gunicorn_config.py
```

The `Procfile` and `render.yaml` are already configured for Render.com, including cron jobs for player sync (every 6h), press conferences (Fri 07:00 UTC), prediction snapshot (Fri 09:00 UTC), and prediction scoring (Tue 06:00 UTC).

---

## Architecture

Built with **Flask**, **PostgreSQL**, **TailwindCSS**, **Claude/OpenAI**, and **LemonSqueezy**.

| Layer | Details |
|-------|---------|
| **Backend** | Flask + 17 blueprints (`routes/`), 25 services (`services/`) |
| **Database** | PostgreSQL — players, fixtures, GW stats, ownership snapshots, predictions, subscriptions, analytics events |
| **Data sources** | FPL Public API (cached), authenticated FPL endpoint via JWT (for My Team / picks), Guardian + BBC RSS (Press Conferences) |
| **AI** | Claude (primary) for Scout and press-conference signal extraction; OpenAI fallback; algorithmic responses for common queries |
| **Payments** | LemonSqueezy (subscriptions, webhook, free trial) |
| **Caching** | In-memory query cache (30 s – 5 min TTL); JWT store, task queue, and rate limiter in dedicated services |
| **Background jobs** | Cron-driven: player sync (6 h), press conferences (Fri), prediction snapshot (Fri), prediction scoring (Tue) |
| **Channels** | Web app, Telegram bot, Twitter autopilot (`intel/`) |

Key services to start reading from: `services/fpl_data.py`, `services/team_scoring.py`, `services/analytics.py`, `services/rival.py`, `services/manager_dna.py`, `services/lemonsqueezy_service.py`, `services/press_conferences.py`.

Deeper architecture in [`FANAP_PROJECT_DOCS.md`](FANAP_PROJECT_DOCS.md).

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

## License

Personal/closed project. FPL data is owned by the Premier League.
