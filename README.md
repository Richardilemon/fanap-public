# fanap

**Fantasy Premier League analytics, built around one question: good manager, or just lucky?**

fanap is a full-stack web app that predicts FPL player points, turns those
predictions into squad, captain and transfer advice, and then grades **its own**
predictions in public: every prediction is frozen before the gameweek deadline
and scored against what actually happened.

I built and ran it end to end: data pipeline, prediction models, web app,
payments, scheduled jobs and deployment. It started as a freemium product and is
now a portfolio project.

> **Status:** the hosted site is offline. The data jobs, the pre-deadline
> captures and the model evaluation still run every gameweek on GitHub Actions in
> the private working repo. This repo is a cleaned public copy of it.

![fanap landing page](docs/screenshots/home.png)

---

## What's interesting here

### 1. A prediction model that can't quietly rewrite its own history

Most FPL tools show predictions. Few show how wrong they were. fanap:

- **Captures predictions before every deadline.** A GitHub Actions job runs every
  3 hours, wakes up only when a deadline is within 48 hours, and stores each
  model's per-player predictions. It refuses to store anything at or after the
  deadline, and fails loudly if a capture is still missing 6 hours out
  ([`intel/gw_tracking.py`](intel/gw_tracking.py)).
- **Scores them once FPL marks the gameweek final**, against official points,
  keyed by player id. This feeds a public accuracy page and a captain-call
  scorecard ([`services/prediction_feedback.py`](services/prediction_feedback.py)).
- **Labels anything rebuilt after the fact** (`*_reconstructed`). Those rows can be
  shown, but they never count as evidence.

### 2. Champion / challenger model evaluation, with rules fixed in advance

New models run in the shadow of the live one, each under a frozen name
(`xg_minutes_v1`, `xg_minutes_v2`, …). A challenger replaces the champion only
if it meets a **promotion rule written down before its first gameweek is
scored**: a one-sided paired test on per-row absolute error, plus win-count and
top-picks conditions. FPL's own `ep_next` runs alongside as a benchmark.

Everything is recorded in an append-only log:
[`docs/model_decisions.md`](docs/model_decisions.md). One example from it
(2026-27, GW10–14):

| | Live model (`ppg_x_fdr`) | Challenger (`xg_minutes_v1`) |
|---|---|---|
| MAE, players who played | 2.26 | **2.03** |
| Gameweeks with the lower MAE | 0/5 | **5/5** |
| Top 10 predicted players, mean actual points | 4.16 | **5.22** |
| Single top pick, actual points per GW | **7.0** | 3.0 |

The challenger is more accurate overall but worse at its single top pick, so it
doesn't win by default. The next challenger adds a last-season prior. A bias
correction was tested and **rejected before approval**. FPL points are skewed
(mean 2.94, median 2.0), so correcting the bias made MAE worse. The log explains
why I didn't chase a better score by shrinking predictions either.

Models: [`services/xp_models.py`](services/xp_models.py) (pure functions, no I/O).
Scoreboard and verdicts: [`scripts/compare_models.py`](scripts/compare_models.py).

### 3. Killing features that failed their own test

fanap used to grade a manager's *decisions*. Before launching that, I set a bar:
managers from the overall top 1,000 must score better than random managers
(one-sided Welch test, p < 0.05). It failed three times, including a re-run with
the rules fixed beforehand on a fresh sample. A separate Decision Quality Score
failed the same test on 8,963 real transfers. Top managers scored *lower*,
because the score rewarded chasing form and penalised late team-news moves.

So the grade was removed, and the site's wording was changed to stop claiming it.
The report card now shows luck (actual vs expected points) and "you vs fanap" on
the calls where you and the model disagreed. Write-ups:
[`docs/report_card_calibration.md`](docs/report_card_calibration.md),
[`docs/decision_quality_check.md`](docs/decision_quality_check.md).

---

## Screenshots

Taken from a local run against the live 2026-27 data (January 2027).

**My Team:** a squad connected by FPL Team ID, with predicted points per player, captain and fixture tags (manager name blurred).

![My Team page](docs/screenshots/my-team.png)

**Track record:** every prediction scored against the real result, with the misses shown.

![Track record page](docs/screenshots/track-record.png)

| Captain compare (Monte Carlo, 10,000 scenarios) | Post-gameweek recap |
|---|---|
| ![Captain compare](docs/screenshots/captain.png) | ![GW recap](docs/screenshots/gw-recap.png) |

**Transfer market:** form, points and 5-gameweek predictions, with a mispricing filter.

![Transfer market](docs/screenshots/transfer-market.png)

---

## Features

| Area | What it does | Where |
|---|---|---|
| **My Team** | Connect with your FPL Team ID; squad view, predicted points, optimal XI, chip timing, Free Hit / Wildcard builder | `routes/my_team.py`, `services/lineup_optimizer.py` |
| **Squad optimiser** | Integer program (PuLP/CBC) that picks the best 15-player £100m squad under every FPL rule | `services/squad_optimizer.py` |
| **Captain engine** | Empirical points distributions + Monte Carlo simulation, adjusted by penalties, fixtures and team news | `services/captain_score.py`, `services/monte_carlo.py`, `services/player_probability.py` |
| **Transfers** | Recommendations over a fixture horizon; mispricing (output vs ownership) and herd-pressure signals | `services/transfer_recommendations.py`, `services/mispricing.py`, `services/herd_pressure.py` |
| **Press conferences** | Claude extracts player-availability signals from FPL news and BBC RSS | `services/press_conferences.py` |
| **Rival mode** | Head-to-head squad comparison and transfer suggestions against a league rival | `services/rival.py` |
| **Report card** | Luck vs expected points and "you vs fanap", graded against the frozen pre-deadline prediction | `services/report_card.py` |
| **Track record** | Prediction accuracy by gameweek; captain-call scorecard | `/analysis/accuracy`, `intel/gw_tracking.py` |
| **AI Scout** | Chat assistant over the app's data (Claude, OpenAI fallback) | `routes/scout.py` |
| **Share cards** | Server-rendered SVG → PNG cards for social sharing | `services/share_cards.py` |
| **Payments** | Polar (cards) and NOWPayments (crypto) checkout with signed webhooks | `services/polar_service.py`, `services/crypto_service.py` |

---

## Architecture

```
FPL public API ──► weekly ETL ──────────────► PostgreSQL ◄──── Flask app (18 blueprints)
BBC RSS / news ──► press-conference job ──────►   │               │
                   (Claude extraction)            │               ├─ services/ (37 modules, mostly pure)
                                                  │               └─ templates/ (Jinja + Tailwind)
deadline − 48h ──► pre-deadline capture ──────────┤
GW final ────────► scoring + post-GW recap ───────┘
                   (all scheduled on GitHub Actions)
```

| Layer | Details |
|---|---|
| **Language** | Python 3.12 |
| **Web** | Flask, Flask-WTF (CSRF), Jinja, Tailwind CSS, gunicorn |
| **Data** | PostgreSQL (Neon), psycopg2, optional Redis; schema and migrations in `sql/` |
| **Modelling** | Pure-Python models, PuLP/CBC integer programming, Monte Carlo simulation |
| **AI** | Anthropic Claude API (press-conference extraction, Scout), OpenAI fallback |
| **Jobs** | GitHub Actions: weekly ETL, deadline-driven captures, scoring, recaps, uptime check; failures open a tracking issue that closes on recovery |
| **Ops** | Docker, Render, Sentry |
| **Security** | HMAC-verified webhooks, rate limiting, session-fixation defence, log sanitising, admin gating |

Design notes worth reading:

- **Seasons are part of every key.** FPL recycles player ids each season, so
  every prediction table is keyed by `(season, …)`. A guard test enforces this
  (`tests/test_season_scoping.py`).
- **Pure core, thin routes.** Optimisers, models and grading maths take plain
  data and return plain data, so they're unit-tested without a database or network.
- **Season rollover is a runbook, not a hope**:
  [`docs/season_rollover.md`](docs/season_rollover.md), with preflight and watch
  scripts in `scripts/`.

---

## Running it locally

Requires Python 3.12 and a PostgreSQL database.

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.lock -r requirements-dev.txt
cp .env.example .env        # then set DATABASE_URL at minimum
FLASK_DEV_SECRET_KEY=1 .venv/bin/python flask_app.py
# http://localhost:5001
```

Load data with the ETL (`weekly_update_auto.py`). Schema is in `sql/`.

Tests (371, no database or network needed for the suite):

```bash
.venv/bin/python -m pytest
```

---

## How it was built

I designed fanap, made the product and modelling decisions, and ran the
evaluations. I used Claude Code as a pair programmer throughout; commits it
helped write carry a `Co-Authored-By` line. Some of the design specs and plans
from that process are in [`docs/superpowers/`](docs/superpowers/).

## Licence and data

Code: [MIT](LICENSE). FPL data belongs to the Premier League; fanap uses only
the public FPL API and isn't affiliated with or endorsed by the Premier League.
