# Decision Report Card: Design

**Date:** 2026-10-29
**Status:** Approved in brainstorming; awaiting written-spec review
**Positioning link:** "Good manager, or just lucky?" (PR #79)

## 1. Goal

Give any FPL manager a per-gameweek grade that separates the quality of their
decisions from their luck, delivered as a public page and a shareable card.

- **Primary job:** sharing (posted on X / in mini-league chats), which pulls in new users.
- **Secondary job:** a weekly reason for existing users to come back.
- **Who can be graded:** any FPL Team ID, without an account. FPL publishes picks
  and transfers publicly after each deadline.

Success means a manager can enter a Team ID and, within seconds, get a card
that says how good their calls were and how lucky they were. The decisions
grade should demonstrably track skill (see §7).

## 2. Grading model (approach A: expected points)

All decisions are measured in **expected points (xP)**: fanap's per-player
prediction for the gameweek, frozen before the deadline (`prediction_snapshots`).

### 2.1 Benchmark xP

`benchmark_xp(player) = predicted_points × (chance_of_playing / 100)`

- `predicted_points`: from `prediction_snapshots` for (season, gameweek, player_id).
- `chance_of_playing`: captured at the deadline (new column, §4.1). Treat
  `NULL` (FPL reports no flag) as 100. For reconstructed weeks (§5) it is
  unknown and taken as 100.

This makes the benchmark match the recommended captain on My Team, which
discounts doubtful players too (`services/lineup_optimizer.py:predict_player_pts`).
The remaining price-tier difference between the two formulas is a known
follow-up (§9).

### 2.2 Captain

Let `extra` = 1 normally, 2 under Triple Captain (the armband's bonus over a
normal pick). The starting XI is picks 1–11 as submitted at the deadline,
before automatic substitutions.

- **Process:** `captain_gap = extra × (benchmark_xp(captain) − max(benchmark_xp(p) for p in starting XI))`.
  The value is ≤ 0, and 0 means the captain was the best option.
- **Luck:** `captain_luck = extra × (armband_actual − benchmark_xp(captain))`, where
  `armband_actual` is the raw points of whoever actually wore the armband.
- **Vice-captain promotion** (captain did not play): the process side still grades
  the original captain choice. `armband_actual` is the vice's raw points; if
  neither played, it is 0.
- **Fanap's pick** shown on the card is the XI player with the highest `benchmark_xp`.

### 2.3 Transfers

For each transfer in the gameweek:

- **Process:** `benchmark_xp(in) − benchmark_xp(out)`. Buying a player flagged
  as unlikely to play therefore counts as poor process. The XI/bench position
  after the transfer is ignored in v1.
- **Luck:** `(actual(in) − actual(out)) − process`.
- **Hits:** subtract `4 × hits` from the process total (from `event_transfers_cost`).
  Hits are a known cost at the deadline, so they count only toward process, not luck.
- **Wildcard / Free Hit:** graded the same way with no hit cost.
- **Missing prediction** for either player (e.g. form 0 after returning from injury):
  the transfer is marked `not_graded` and excluded from both totals.

### 2.4 Headline numbers

- `decisions_xp = captain_gap + Σ transfer process − hit cost`
- `luck_pts = captain_luck + Σ transfer luck`
- Each maps to a letter (A+ … F) using cutoffs from calibration (§7). A one-line
  verdict combines them, e.g. "Good calls, bad luck".
- **Season:** sums of `decisions_xp` and `luck_pts` over graded gameweeks
  (GW2 onward), flagged when any reconstructed weeks are included.

### 2.5 Out of scope for v1

- Bench order
- Timing of chip plays
- Transfers judged over more than one gameweek
- Grading GW1. At the GW1 deadline every player's form is 0, so the model
  produces no predictions, live or reconstructed.

## 3. Components

| Unit | Responsibility | Depends on |
|---|---|---|
| `services/report_card.py` → `grade_gameweek(...)` | Pure grading: all of §2. No DB or network. | nothing |
| `services/report_card.py` → loader | Fetch picks / transfers / live points from FPL; xP + chance from DB; call `grade_gameweek`; cache | `scripts/fpl_api_client.py`, `services/db.py` |
| `report_cards` table | Cache of finished-GW results | — |
| `routes/report_card.py` | `/report-card`, `/report-card/<team_id>` | loader, rate limit |
| `services/share_cards.py` → `report_card_card()` | 1200×630 SVG/PNG | existing card helpers |
| `scripts/reconstruct_predictions.py` | One-off backfill + GW8 validation | FPL API, DB |

`grade_gameweek` signature:

```python
grade_gameweek(
    picks: list[dict],          # element, position (1-15), is_captain, is_vice_captain, multiplier
    transfers: list[dict],      # element_in, element_out for this GW
    chip: str | None,           # 'wildcard' | 'freehit' | '3xc' | 'bboost' | None
    hit_cost: int,              # event_transfers_cost
    xp: dict[int, float],       # predicted_points by player_id
    chance: dict[int, int],     # chance_of_playing by player_id (missing → 100)
    actual: dict[int, int],     # raw total_points by player_id
) -> dict                       # captain, transfers[], decisions_xp, luck_pts, not_graded count
```

Letters are applied outside this function by `grade_letters(result, cutoffs)`,
so the cutoffs can change under a new grading version without touching the math.

## 4. Data

### 4.1 Schema changes

- `prediction_snapshots`: add `chance_of_playing SMALLINT NULL`, populated by
  `capture_predictions_snapshot` from bootstrap `chance_of_playing_next_round`.
  Public predictions are unaffected.
- New table:

```sql
CREATE TABLE report_cards (
    season           TEXT    NOT NULL,
    team_id          INTEGER NOT NULL,
    gameweek         INTEGER NOT NULL,
    grading_version  INTEGER NOT NULL,
    team_name        TEXT    NOT NULL,
    payload          JSONB   NOT NULL,   -- grade_gameweek result + letters
    reconstructed    BOOLEAN NOT NULL,   -- xP came from ppg_x_fdr_reconstructed
    computed_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (season, team_id, gameweek, grading_version)
);
```

Season is part of every key and join because FPL reuses `player_id` across seasons.

### 4.2 Sources

- FPL public endpoints:
  - `entry/{id}/` (team name only; never store or show the manager's real name)
  - `entry/{id}/event/{gw}/picks/` (picks, chip, `event_transfers_cost`)
  - `entry/{id}/transfers/` (all season transfers, filtered by `event`)
  - `event/{gw}/live/` (actual points; shared across all teams, cached)
- xP source per gameweek:
  - Live `ppg_x_fdr` rows when they exist (GW8+).
  - Otherwise `ppg_x_fdr_reconstructed` rows (GW2–7). The card is then marked reconstructed.

### 4.3 Caching rules

- Cache only gameweeks that are final: `finished` and `data_checked` in bootstrap,
  after FPL's 09:00 UK lockdown.
- Never write a partial result. Any FPL error leaves the cache untouched and
  shows "Couldn't reach FPL. Try again shortly."
- First lookup of a new Team ID costs about 2 + N requests (entry, transfers, picks
  per GW). Live data is shared. Later lookups read from the DB.

## 5. Backfill (GW2–7)

`scripts/reconstruct_predictions.py`:

1. For every player, fetch `element-summary/{id}/` history (throttled, one-time).
2. For each target GW, compute as of that deadline:
   - **form:** mean of total points from matches whose kickoff falls in the 30 days
     before the deadline, matching FPL's definition
   - **price:** `value` at that GW
   - **fixture difficulty:** from fixtures
3. Apply the same formula as `capture_predictions_snapshot` (form × FDR
   multiplier × price tier, DGW handling, skip form ≤ 0).
4. **Validation gate:** reconstruct GW8 first and compare with the live GW8 snapshot.
   Write GW2–7 only if:
   - Pearson r ≥ 0.98, and
   - mean absolute difference ≤ 0.15 pts, and
   - the top-20 players by xP overlap by ≥ 18.

   Otherwise stop, report, and launch from GW8 (accepted fallback).
5. Write rows with `prediction_method = 'ppg_x_fdr_reconstructed'`.
   `chance_of_playing` stays NULL.
6. Reconstructed rows never feed the public Track Record / accuracy pages.
   Their queries filter `prediction_method = 'ppg_x_fdr'`, and a test enforces this.

## 6. Page, card and sharing

- **`/report-card`:** a Team ID input that redirects to `/report-card/<team_id>`.
- **`/report-card/<team_id>?gw=N`:** defaults to the latest final GW, with
  previous/next navigation. Sections:
  1. headline grades + verdict
  2. captain row: yours vs fanap's, xP and actual
  3. transfers: in → out, xP diff, actual diff, hit, `not graded` badge
  4. season strip: per-GW bars, reconstructed weeks marked
  5. calls to action: share card, grade a rival, connect for full breakdown
- **Share PNG:** `/share/report-card/<team_id>/<gw>.png`, built server-side from the
  cache. It is unsigned, since all inputs are public and server-computed.
  - Layout: header "GW{n} REPORT CARD", Decisions letter + xP, Luck letter + pts,
    verdict, captain line, team name, `fanap.sbs/report`.
- **Link previews:** OG/Twitter meta on the page point at the PNG.
- **Privacy:** team name only; the manager's real name is never fetched into the payload.
- **Rate limit:** `services/rate_limit.enforce('report_card_lookup', ip, …)` on
  uncached Team ID lookups (initial: 20/hour/IP). Cached reads are not limited.
- **Pricing:** free in v1, no account needed.
- **Feature flag:** env var `REPORT_CARD_ENABLED`. When unset, routes 404 and
  nothing links to them.

## 7. Calibration (before letters go public)

1. Grade GW2–8 for about 300 random Team IDs plus about 50 top-1k managers.
2. Set letter cutoffs on `decisions_xp` and `luck_pts` so about 10% of
   gameweeks land at A or above and about 10% at F.
3. **Skill check (go/no-go):** top managers' mean season `decisions_xp` must be
   higher than random managers' (one-sided test, p < 0.05). If not, stop and rethink
   the grading before launch.
4. Commit the cutoffs and the calibration summary (`docs/report_card_calibration.md`).
   They define `grading_version = 1`.

## 8. Testing

- `grade_gameweek` unit tests with hand-computed expectations:
  - captain is best / is not best
  - vice promotion
  - Triple Captain
  - Wildcard and Free Hit
  - hits
  - not-graded transfer
  - no transfers
  - double and blank gameweeks
- Loader tests with recorded FPL fixtures (no live API):
  - live vs reconstructed xP selection
  - no caching for non-final GWs or on FPL failure
  - team name only in the payload
- Reconstruction regression test: GW8 reconstruction on recorded data meets
  the §5 thresholds.
- Season-scoping: extend `tests/test_season_scoping.py` to the new queries.
- Track Record isolation: a test that reconstructed rows never reach accuracy queries.
- Routes:
  - page render
  - PNG render
  - OG tags
  - rate limit
  - 404 when the flag is off

## 9. Rollout

1. Add the `chance_of_playing` column and capture (live from the next deadline).
2. Run the reconstruction: validate GW8, then backfill GW2–7 (or fall back to GW8+).
3. Build the grading service, page and card behind `REPORT_CARD_ENABLED`.
4. Calibrate (§7) and record `grading_version = 1`.
5. Launch: link from the landing page and `/gw-recap`; add a "Grade your gameweek"
   post to the Twitter autopilot.

Render being suspended blocks step 5 only.

**Separate follow-ups (not part of this work):**
- The Free Hit / Wildcard builder picks its captain by FPL `ep_next`
  (`lineup_optimizer.py:440`) instead of fanap's prediction.
- Unify `predict_player_pts` and the snapshot formula (price tier, chance of playing).
- Mini-league grading, automatic tweets, email delivery.

## 10. Risks

| Risk | Mitigation |
|---|---|
| FPL API changes | Isolated in the loader; recorded-fixture tests catch shape changes |
| Reconstruction too inaccurate | §5 gate; launch from GW8 |
| Grades don't reflect skill | §7 go/no-go check |
| Scraping FPL through fanap | Per-IP limit on uncached lookups; cache final GWs |

---

## Amendment 2026-10-31: luck and You vs fanap replace the decisions grade

The §7 skill check failed three times (docs/report_card_calibration.md), so
grading_version 1 changes what the card claims. Where this amendment and the
sections above disagree, this amendment wins.

- **No decisions grade.** No decisions letter, no "Good calls, bad luck" verdict.
  `decisions_xp` is still computed and stored in the payload but never shown.
- **Luck** is shown as a band (Very lucky, Lucky, About fair, Unlucky, Very unlucky)
  plus points vs expected. Bands are calibrated so ~10% of gameweeks land at each
  extreme.
- **You vs fanap.** A call is a disagreement when (captain) the manager didn't
  captain the player with the highest benchmark xP in their XI, or (transfer) a
  graded transfer's xP gain is negative, i.e. fanap rated the player sold above
  the player bought. The call goes to whoever's player scored more actual points
  (captain: the armband holder, so the vice if the captain blanked); equal is a
  draw. Transfers fanap agreed with are not calls. The card shows the week's
  score and the season's.
- **Payload.** `letters` is renamed `summary`: `{luck, calls, you, fanap, draws}`;
  `None` still means "not enough to grade". Transfers gain `actual_in` and
  `actual_out`.
- **Season strip** shows luck per gameweek.
- **Calibration** (`scripts/calibrate_report_card.py`) sets the luck bands only.
