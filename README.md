# Fanap - Fantasy Premier League Analytics Platform

Fanap is a comprehensive FPL (Fantasy Premier League) analytics and decision-support platform that helps managers make data-driven decisions through advanced statistics, AI-powered advice, and behavioral insights.

## Features Overview

| Feature | Description |
|---------|-------------|
| **Dashboard** | Real-time GW stats, top performers, and team summary |
| **League Leaders** | Top scorers, assisters, and team stats with visualizations |
| **Fixtures** | Fixture Difficulty Rating (FDR) matrix for planning |
| **Analysis Suite** | Hidden gems, player comparison, and deep-dive research |
| **Transfer Market** | Player rankings, differentials, and transfer intelligence |
| **My Team** | Squad management with Fanap Score and chip tracking |
| **Scout** | AI-powered conversational assistant for FPL advice |
| **Rival Mode** | Head-to-head analysis and H2H strategy |
| **Manager DNA** | Behavioral profiling and decision tracking |

---

## Getting Started

### Prerequisites

- Python 3.9+
- PostgreSQL database (Neon recommended)
- FPL account (optional, for full features)

### Installation

```bash
# Clone the repository
git clone https://github.com/yourusername/fanap.git
cd fanap

# Install dependencies
pip install -r requirements.txt

# Set up environment variables
cp .env.example .env
# Edit .env with your database URL and API keys
```

### Environment Variables

```bash
# Required
DATABASE_URL=postgresql://user:password@host/database?sslmode=require

# Optional (for AI Scout)
ANTHROPIC_API_KEY=sk-ant-...

# Flask
FLASK_SECRET_KEY=your-secret-key
```

### Running the Application

```bash
# Start the Flask server
python flask_app.py

# Access at http://localhost:5001
```

---

## Feature Documentation

### 1. Dashboard

**Route:** `/dashboard`

The home page provides a quick overview of your FPL status:

- **Gameweek Status**: Current GW number and deadline countdown
- **Top Performers**: Top 4 players of the gameweek with goals, assists, and bonus points
- **Upcoming Fixtures**: Next gameweek's matches
- **Team Summary** (if connected): Total points, overall rank, team value, and bank balance
- **Quick Links**: Access to watchlist and league standings

---

### 2. League Leaders

**Route:** `/league-leaders`

Statistical leaderboards with visual charts:

- **Top Scorers**: Players ranked by goals scored (bar chart visualization)
- **Top Assisters**: Players ranked by assists provided
- **Top Points**: Players ranked by total FPL points
- **Defense Stats**: Teams ranked by clean sheet percentage
- **Attack Stats**: Teams ranked by goals scored

All data is cached for 5 minutes for performance.

---

### 3. Fixtures & FDR Matrix

**Route:** `/fixtures`

Plan your transfers with fixture difficulty analysis:

- **FDR Matrix**: Color-coded grid showing next 5 gameweeks of fixtures for all teams
- **Difficulty Levels**:
  - Green (1-2): Easy fixtures
  - Yellow (3): Medium fixtures
  - Red (4-5): Difficult fixtures
- **Team Filter**: Focus on specific teams
- **Gameweek Navigation**: Browse past and future fixtures

---

### 4. Analysis Suite

Three specialized analysis tools:

#### 4a. Discovery (Hidden Gems)

**Route:** `/analysis/discovery`

Find undervalued players before they rise in ownership:

- **Ownership Filter**: Set maximum ownership threshold (default 5%)
- **Position Filter**: Filter by GK, DEF, MID, FWD
- **Predicted Fixtures**: See upcoming difficulty for each player
- **Quick Stats**: Average price, average points, player count
- **Watchlist Integration**: Add players directly to your watchlist

#### 4b. Player Comparison

**Route:** `/analysis/compare?p1=Salah&p2=Palmer`

Head-to-head player comparison:

- **Side-by-Side Stats**: Total points, form, price, ownership
- **Fixture Comparison**: Next 5 fixtures for each player
- **Position Matching**: Compare players in the same position
- **Visual Indicators**: Clear winner highlighting

#### 4c. Player Research

**Route:** `/analysis/player?name=Haaland`

Deep-dive into individual player performance:

- **Player Profile**: Team, position, price, ownership
- **Season Stats**: Total points, goals, assists, clean sheets
- **Recent Form**: Last 10 gameweek performances
- **Upcoming Fixtures**: Next 5 matches with FDR
- **Predicted Points**: Expected returns based on:
  - Points per game (PPG)
  - Fixture difficulty multipliers (easy: 1.3x, medium: 1.0x, hard: 0.75x)
- **Watchlist Button**: Quick add/remove

---

### 5. Transfer Market

**Route:** `/transfers`

Comprehensive transfer analysis hub:

#### Player Rankings
- **Top 30 Players**: Ranked by total points with position filter
- **Differentials**: Low-ownership players with high returns
- **Predicted Points**: 5-gameweek projections based on FDR

#### Transfer Activity
- **Risers**: Most transferred-in players
- **Fallers**: Most transferred-out players
- **Net Transfers**: Transfer balance indicators

#### Player Search
Search any player to see:
- Current price and form
- Transfer activity (in/out/net)
- Injury news and playing chance
- Team and position info

#### Advanced Analysis (requires team connection)
- **Transfer DNA**: Your historical transfer patterns and success rate
- **Anti-Template Analysis**: Contrarian picks vs. the crowd
- **Transfer Timing Intelligence**: Optimal timing based on your history

---

### 6. My Team

**Route:** `/my-team`

Squad management and team analysis:

#### Connection Methods
1. **Team ID**: Enter your FPL team ID (found in your team URL)
2. **FPL Login**: Login with credentials to see pending picks

#### Squad Display
- **Pitch Visualization**: 11-player starting lineup organized by position
- **Substitutes Bench**: 4 bench players
- **Player Cards**: Name, team, form, and total points
- **Captain Indicators**: (C) and (VC) badges

#### Team Summary
- Total points and overall rank
- Team value and bank balance
- GW points and GW rank
- Free transfers available
- Transfer hits taken

#### Fanap Team Score

A proprietary 0-100 score evaluating your team quality:

| Component | Weight | What It Measures |
|-----------|--------|------------------|
| **Squad Strength** | 40% | Expected points using xG/xA, fixtures, form |
| **Structure** | 25% | Budget efficiency, bench quality, premium distribution |
| **Risk** | 15% | Injury risk, club stacking, rotation concerns |
| **Flexibility** | 20% | Free transfers, bank balance, pivot potential |

**Grades:** A+ (90+), A (80-89), B+ (75-79), B (70-74), C+ (65-69), C (60-64), D (50-59), F (<50)

#### Chips Tracking
- **Wildcard**: Unlimited free transfers (1 per half-season)
- **Free Hit**: Temporary team for one GW
- **Bench Boost**: Bench players score points
- **Triple Captain**: 3x captain points

Shows availability per half-season and usage history.

#### Additional Features
- **Leagues**: Your mini-league standings
- **Watchlist**: Manage tracked players
- **Squad FDR**: Fixture difficulty for players in your squad

---

### 7. Scout (AI Assistant)

**Route:** `/scout`

Conversational AI for FPL advice:

#### Capabilities
- **Captain Selection**: Get captain recommendations with reasoning
- **Transfer Advice**: Suggestions based on your team and budget
- **Differential Picks**: Low-owned players to consider
- **Fixture Analysis**: Which teams have good/bad runs
- **H2H Strategy**: Tactics for head-to-head matchups
- **Watchlist Management**: "Add Salah to watchlist", "Show my watchlist"

#### How It Works
1. Algorithmic responses for common queries (fast, no API cost)
2. AI synthesis using Claude/GPT for complex questions (requires API key)
3. Context-aware: uses your team data, rival info, and manager profile

#### Example Queries
```
"Who should I captain this week?"
"Suggest a midfielder under 8m"
"Compare Haaland vs Kane"
"What differentials should I consider?"
"Add Palmer to my watchlist"
```

---

### 8. Rival Mode

**Route:** `/rival`

Head-to-head analysis for competitive matchups:

#### Rival Selection
- Browse mini-league rivals
- View cup opponent
- Enter any team ID manually
- Browse league participants

#### Squad Comparison
- **Side-by-side squads**: See both teams at a glance
- **Shared players**: Highlighted (these cancel out)
- **Differentials**: Players only in one squad (these matter)
- **Points gap**: Current standings difference

#### H2H Strategy
The system analyzes your matchup and recommends a strategy:

| Strategy | When Used | Approach |
|----------|-----------|----------|
| **Defensive** | Leading by 20+ points | Safe captain, template players |
| **Balanced** | Close match | Mix of safety and upside |
| **Aggressive** | Trailing slightly | Take calculated differentials |
| **Desperate** | Trailing significantly | Maximum differentials needed |

Includes:
- Captain advantage analysis
- Key battles (your differentials vs. theirs)
- Transfer suggestions for H2H advantage

---

### 9. Settings & Profile

**Route:** `/settings`

#### Preferences
- **Default Position Filter**: Set your preferred position view
- **Show xG Stats**: Toggle expected goals/assists display
- **Compact Tables**: Condensed table layouts
- **FDR Lookahead**: Number of gameweeks to show (default: 5)

#### Cache Management
Clear all cached data to refresh statistics.

#### Profile (`/profile`)
View your FPL profile:
- Manager name and team name
- Region and favorite team
- Current season stats
- Historical seasons performance
- Chips usage history

---

## API Endpoints

### Team Scoring API

```bash
# Get score for connected team
GET /api/team-score
GET /api/team-score?horizon=3  # Custom horizon (3-8 GWs)

# Get score for any team
GET /api/team-score/<team_id>
```

**Response:**
```json
{
  "score": 76,
  "grade": "B+",
  "breakdown": {
    "squad_strength": { "score": 78, "total_xp": 285.5, ... },
    "structure": { "score": 72, "efficiency": 85, ... },
    "risk": { "score": 90, "injury_risk_count": 0, ... },
    "optionality": { "score": 65, "free_transfers": 1, ... }
  },
  "insights": [
    { "category": "squad_strength", "severity": "low", "message": "Strong squad" }
  ],
  "meta": { "team_id": 12345, "gameweek": 22, "horizon_gws": 5 }
}
```

### Rival API

```bash
GET /api/rival/leagues              # User's mini-leagues
GET /api/rival/league/<id>/rivals   # Rivals in a league
GET /api/rival/cup                  # Cup opponent
GET /api/rival/compare/<id>         # Full comparison data
```

---

## Architecture

### Services

| Service | Purpose |
|---------|---------|
| `fpl_data.py` | Database queries, caching, core stats |
| `team_scoring.py` | Fanap Score calculation |
| `analytics.py` | H2H comparison algorithms |
| `rival.py` | Squad fetching and comparison |
| `manager_dna.py` | Behavioral profiling |
| `herd_pressure.py` | Crowd behavior tracking |

### Data Sources

- **FPL Public API**: Player data, team picks, fixtures
- **PostgreSQL**: Historical stats, user profiles, ownership snapshots
- **AI APIs**: Claude (Anthropic) or GPT-3.5 (OpenAI) for Scout

### Caching Strategy

| Data | TTL |
|------|-----|
| Bootstrap (players, teams) | 5 minutes |
| League leaders | 5 minutes |
| FDR matrix | 5 minutes |
| Player stats | 5 minutes |
| Current gameweek | 1 minute |
| Team picks | 1 minute |

---

## Database Schema

Key tables:

- `players` - Player master data
- `player_gameweek_stats` - Per-GW performance including xG/xA
- `fixtures` - Match data with FDR ratings
- `teams` - Team info and strength metrics
- `game_weeks` - GW deadlines and status
- `users` - Fanap user profiles (for DNA tracking)
- `manager_decisions` - Transfer/captain decision history
- `ownership_snapshots` - Daily ownership tracking

---

## Testing

```bash
# Run all tests
pytest tests/ -v

# Run specific test file
pytest tests/test_team_scoring.py -v

# Run with coverage
pytest tests/ --cov=services
```

---

## Contributing

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/amazing-feature`)
3. Commit changes (`git commit -m 'Add amazing feature'`)
4. Push to branch (`git push origin feature/amazing-feature`)
5. Open a Pull Request

---

## License

This project is for personal/educational use. FPL data is owned by the Premier League.

---

## Acknowledgments

- Fantasy Premier League API
- Neon (PostgreSQL hosting)
- Anthropic (Claude API)
- The FPL community

---

Built with Flask, PostgreSQL, TailwindCSS, and Claude AI.
