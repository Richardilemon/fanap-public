"""
Captain Score Service — Wave 1b architectural anchor.

Combines the empirical points distribution (from player_probability) with
context signals (penalty_taker, press_conf, fixture, end_of_season) into
an adjusted captain score. Future priorities (P2-rich, P8b, FBref) plug
in as additional signals + config entries without touching the interface.

Combiner: multiplicative. Position scope: MID + FWD only (v1).
Shadow-mode: every score() call writes to captain_score_log so we can
backtest CORR(adjusted, total_points) vs CORR(empirical, total_points)
after 2-3 live GWs and decide whether to flip the user-facing default
from empirical to adjusted.
"""
import os
import json
import logging
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Set

import psycopg2
import psycopg2.extras
from dotenv import load_dotenv

from services.db import get_pool, execute as db_execute

load_dotenv()
logger = logging.getLogger(__name__)


# =============================================================================
# Configuration — retuning = edit this block + redeploy
# =============================================================================

CAPTAIN_SCORE_CONFIG = {
    # Penalty taker — multiplicative bonus on mean, additive bonus on ceiling.
    # Priority 1 = primary taker, 2 = backup. Backup-only is rare; the
    # multiplier reflects the floor uplift, not a routine expectation of pens.
    'penalty_taker': {
        1: {'mean_mult': 1.05, 'ceiling_add': 3.0},
        2: {'mean_mult': 1.02, 'ceiling_add': 1.0},
    },

    # Press conf — multiplicative dampener on mean keyed to availability signal.
    # injured/suspended ≈ kill score (player won't play); rotation_risk applies
    # a meaningful but not fatal cut. Calibrated against the v3 review's
    # Day 3 (Knee-Jerk) cases.
    'press_conf': {
        'injured':       {'mean_mult': 0.05, 'risk_flag': 'availability_critical'},
        'suspended':     {'mean_mult': 0.05, 'risk_flag': 'availability_critical'},
        'doubt':         {'mean_mult': 0.75, 'risk_flag': 'availability_doubt'},
        'rotation_risk': {'mean_mult': 0.80, 'risk_flag': 'rotation_risk'},
        'returning':     {'mean_mult': 0.90, 'risk_flag': 'returning_uncertain'},
        'available':     {'mean_mult': 1.00, 'risk_flag': None},  # no-op confirmation
    },

    # Fixture — FDR weights are roughly inverse of difficulty (1 = easiest,
    # 5 = hardest). Home gets a small advantage. DGW gets a bonus reflecting
    # double the scoring opportunity (capped).
    'fixture': {
        'home_advantage': 1.03,
        'fdr_weight': {1: 1.10, 2: 1.05, 3: 1.00, 4: 0.92, 5: 0.85},
        'dgw_multiplier': 1.50,        # cap at +50% — two avg fixtures isn't 2x
        'no_fixture_mult': 0.0,         # bye/blank GW — can't captain
    },

    # End-of-season heuristic (Wave 1f).
    # Dormant when bootstrap.teams.played == 0 (no league table to read from).
    'end_of_season': {
        'gw_threshold': 35,
        'top_n_teams':  6,
        'mean_mult':    0.85,
        'risk_flag':    'eos_rotation',
    },

    # Wave 2 v1 — starter probability (FPL-derived; FBref would refine this
    # in Wave 2.5). Bands keyed to typical FPL rotation thresholds.
    'starter_probability': {
        'lookback_gws': 6,
        'min_sample':   3,        # below this, signal returns None
        'bands': [
            # (min_starts_pct, mean_mult, risk_flag_or_None)
            (0.85, 1.00, None),                   # regular starter — no adjustment
            (0.65, 0.95, None),                   # probable starter — light haircut
            (0.40, 0.80, 'rotation_risk_starts'),  # rotation player
            (0.00, 0.50, 'sub_specialist'),        # almost always a sub
        ],
    },

    # Wave 2.5 — xGI regression-to-mean. Replaces the Wave 2 v1 per-90 xGI
    # level signal, which double-counted the empirical distribution (xGI and
    # recent points are correlated, so boosting by level just amplified
    # variance). This instead measures the GAP between a player's underlying
    # xGI rate and their actual goal-involvement rate over the window:
    #     gap = xgi_per_90 - actual_gi_per_90
    # A positive gap = underperforming (xGI exceeds actual returns), i.e.
    # finishing variance has been against them → due to regress UP → boost.
    # A negative gap = overperforming (actual exceeds xGI, hot finishing /
    # penalties / deflections) → due to regress DOWN → dampen. This is
    # information orthogonal to the empirical mean, which is built on actuals.
    # Multipliers are modest: regression is a tendency, and captaincy is a
    # single-GW call where variance dominates.
    'xgi_regression': {
        'lookback_gws': 6,
        'min_minutes':  270,   # ~3 full games — regression needs a real sample
        'bands': [
            # (min_gap_per_90, mean_mult, flag)  gap = xgi/90 - actual_gi/90
            (0.30,  1.05, 'due_positive_regression'),  # big underperformer → up
            (0.10,  1.02, None),
            (-0.10, 1.00, None),                       # roughly in line
            (-0.30, 0.98, None),
            (-99.0, 0.95, 'overperforming'),           # big overperformer → down
        ],
    },
}


@dataclass
class CaptainScore:
    player_id: int
    player_name: str
    empirical: Dict
    adjusted_mean: float
    adjusted_ceiling: float
    adjusted_floor: float
    risk_flags: List[str] = field(default_factory=list)
    signals_used: Dict = field(default_factory=dict)
    delta_pct: float = 0.0  # (adjusted_mean - empirical_mean) / empirical_mean * 100

    def to_dict(self) -> Dict:
        return asdict(self)


# =============================================================================
# Service
# =============================================================================

class CaptainScoreService:
    """Combines empirical distribution + context signals into a captain score."""

    SCOPE_POSITIONS = {'MID', 'FWD'}  # v1 scope
    SCOPE_ELEMENT_TYPES = {3, 4}      # FPL: 1=GK 2=DEF 3=MID 4=FWD

    def __init__(self):
        self.database_url = os.getenv('DATABASE_URL')
        if not self.database_url:
            raise ValueError('DATABASE_URL not set')
        # Lazy bootstrap cache; refreshed once per service instance.
        self._bootstrap = None
        self._players_by_id: Dict[int, Dict] = {}
        # Per-instance signal caches — keyed so a single rank_candidates() call
        # fetches PK takers once + press_conf signals once for a given (gw, season).
        self._pk_cache: Dict[str, List[tuple]] = {}
        self._press_conf_cache: Dict[tuple, Dict[str, Dict]] = {}
        # All-season fixtures keyed per season: {season: {team_id: {gw: [fx, ...]}}}
        # Bulk-fetched once per season. Replaces the deadline-gated FDR matrix
        # lookup so historical backtests work too (A.2).
        self._fixtures_cache: Dict[str, Dict[int, Dict[int, List[Dict]]]] = {}
        # Bulk empirical distributions keyed by full_name (player_gameweek_stats
        # uses "Aaron Ramsey" format, so we bridge via bootstrap full_name).
        self._dist_cache: Dict[str, Dict[str, Dict]] = {}
        # Wave 2 v1 — per-player form history for starter_probability and
        # per_90_xgi signals. {season: {full_name: [{gw, starts, minutes, xgi}, ...]}}
        # Same player_gameweek_stats source as empirical distributions, but kept
        # as a richer per-GW history for as-of computations.
        self._form_cache: Dict[str, Dict[str, List[Dict]]] = {}

    # -------------------------------------------------------------------------
    # Bootstrap helpers
    # -------------------------------------------------------------------------

    def _get_bootstrap(self) -> Dict:
        if self._bootstrap is None:
            try:
                from scripts.fpl_api_client import FPLAPIClient
                self._bootstrap = FPLAPIClient().get_bootstrap_static() or {}
                self._players_by_id = {p['id']: p for p in self._bootstrap.get('elements', [])}
            except Exception as e:
                logger.warning(f'[captain_score] bootstrap fetch failed: {e}')
                self._bootstrap = {}
        return self._bootstrap

    def _get_player(self, player_id: int) -> Optional[Dict]:
        self._get_bootstrap()
        return self._players_by_id.get(player_id)

    # -------------------------------------------------------------------------
    # Signal extractors — each returns a small dict or None
    # -------------------------------------------------------------------------

    def _get_distributions(self, season: str) -> Dict[str, Dict]:
        """
        Bulk-fetch empirical distributions for all players in one SQL query,
        keyed by player_gameweek_stats.player_name (full name like
        'Aaron Ramsey'). Cached per (season) for the service instance lifetime.
        """
        if season in self._dist_cache:
            return self._dist_cache[season]
        dists: Dict[str, Dict] = {}
        try:
            from services.player_probability import get_all_distributions
            dists = get_all_distributions(season=season, n_games=10) or {}
        except Exception as e:
            logger.warning(f'[captain_score] bulk distributions fetch failed: {e}')
        self._dist_cache[season] = dists
        return dists

    def _get_empirical(self, player: Dict, season: str) -> Optional[Dict]:
        """Resolve a bootstrap player to their empirical distribution via the
        full-name bridge. Uses the season-wide cache — DO NOT use in score()
        for historical GWs because it has future-leak (always pulls last 10
        of season, regardless of target). Use _get_empirical_as_of instead."""
        full_name = f"{player.get('first_name', '')} {player.get('second_name', '')}".strip()
        if not full_name:
            return None
        return self._get_distributions(season).get(full_name)

    def _get_empirical_as_of(
        self,
        player: Dict,
        gw: int,
        season: str,
        n_games: int = 10,
    ) -> Optional[Dict]:
        """Compute empirical distribution from points history STRICTLY BEFORE
        target gw — no future leak. Uses the form cache so no extra DB hit.

        Returns same shape as player_probability.get_player_distribution:
        {mean, std, floor, ceiling, p_blank, p_5plus, p_10plus, sample_size}.
        """
        full_name = f"{player.get('first_name', '')} {player.get('second_name', '')}".strip()
        if not full_name:
            return None
        history = self._get_player_form(season).get(full_name, [])
        prior = [g for g in history if g['gw'] < gw]
        if len(prior) < 3:
            return None
        recent = prior[-n_games:]
        pts = [g['pts'] for g in recent]
        return self._compute_distribution(pts)

    @staticmethod
    def _compute_distribution(points: List[float]) -> Optional[Dict]:
        """Match the shape produced by player_probability._compute_distribution
        so downstream consumers don't have to special-case."""
        n = len(points)
        if n == 0:
            return None
        sorted_pts = sorted(points)
        mean = sum(points) / n
        variance = sum((x - mean) ** 2 for x in points) / n
        std = variance ** 0.5

        def _percentile(s, p):
            if not s:
                return 0.0
            k = (len(s) - 1) * (p / 100.0)
            f = int(k)
            c = min(f + 1, len(s) - 1)
            return s[f] + (s[c] - s[f]) * (k - f)

        return {
            'mean': mean,
            'std': std,
            'floor': _percentile(sorted_pts, 10),
            'ceiling': _percentile(sorted_pts, 90),
            'p_blank': sum(1 for x in points if x <= 2) / n,
            'p_5plus': sum(1 for x in points if x >= 5) / n,
            'p_10plus': sum(1 for x in points if x >= 10) / n,
            'sample_size': n,
        }

    def _get_pk_takers(self, season: str) -> List[tuple]:
        """Cached per (season) for the service instance lifetime. Uses the
        shared connection pool to avoid per-call SSL handshake cost."""
        if season in self._pk_cache:
            return self._pk_cache[season]
        rows: List[tuple] = []
        try:
            result = db_execute(
                'SELECT player_name, priority FROM penalty_takers WHERE season = %s',
                (season,),
            )
            rows = [(r['player_name'], r['priority']) for r in result]
        except Exception as e:
            logger.warning(f'[captain_score] penalty_takers fetch failed: {e}')
        self._pk_cache[season] = rows
        return rows

    def _signal_penalty_taker(self, player: Dict, season: str) -> Optional[Dict]:
        """Return {'priority': 1|2} if player matches a PK taker row, else None."""
        web_name = (player.get('web_name') or '').lower()
        if not web_name:
            return None
        web_tokens = set(web_name.split())
        for pk_name, priority in self._get_pk_takers(season):
            if not pk_name:
                continue
            if web_tokens & set(pk_name.lower().split()):
                return {'priority': priority}
        return None

    def _get_press_conf_signals(self, gw: int, season: str) -> Dict[str, Dict]:
        """Cached per (gw, season). Returns empty dict on any failure."""
        key = (gw, season)
        if key in self._press_conf_cache:
            return self._press_conf_cache[key]
        signals: Dict[str, Dict] = {}
        try:
            from services.press_conferences import get_press_conference_service
            signals = get_press_conference_service().get_signals(
                gw, season, min_confidence=0.6
            ) or {}
        except Exception as e:
            logger.warning(f'[captain_score] press_conf fetch failed: {e}')
        self._press_conf_cache[key] = signals
        return signals

    def _signal_press_conf(self, player: Dict, gw: int, season: str) -> Optional[Dict]:
        """Return {'signal': str, 'confidence': float, 'quote': str|None} or None.
        Uses services.name_bridge.press_name_matches_element so the matching
        rules stay consistent with herd_pressure and any other consumer."""
        signals = self._get_press_conf_signals(gw, season)
        if not signals:
            return None
        from services.name_bridge import press_name_matches_element
        for press_name, sig in signals.items():
            if press_name_matches_element(press_name, player):
                return sig
        return None

    def _get_player_form(self, season: str) -> Dict[str, List[Dict]]:
        """Bulk-fetch per-player per-GW form history (starts, minutes, xGI,
        total_points) for the season, keyed by full player_name. Cached per
        season. total_points lets us compute empirical distribution as-of
        any target GW without a separate fetch."""
        if season in self._form_cache:
            return self._form_cache[season]
        index: Dict[str, List[Dict]] = {}
        try:
            rows = db_execute(
                """
                SELECT player_name, gameweek,
                       COALESCE(starts, false)::bool AS starts,
                       COALESCE(minutes, 0)::int    AS minutes,
                       COALESCE(expected_goal_involvements, 0)::float AS xgi,
                       COALESCE(goals_scored, 0)::int + COALESCE(assists, 0)::int AS gi,
                       COALESCE(total_points, 0)::float AS pts
                FROM player_gameweek_stats
                WHERE season = %s
                ORDER BY player_name, gameweek
                """,
                (season,),
            )
            for r in rows:
                index.setdefault(r['player_name'], []).append({
                    'gw': r['gameweek'],
                    'starts': r['starts'],
                    'minutes': r['minutes'],
                    'xgi': r['xgi'],
                    'gi': r['gi'],
                    'pts': r['pts'],
                })
        except Exception as e:
            logger.warning(f'[captain_score] player form bulk fetch failed: {e}')
        self._form_cache[season] = index
        return index

    def _player_form_window(self, player: Dict, gw: int, season: str, lookback: int) -> List[Dict]:
        """Last `lookback` games STRICTLY BEFORE `gw` for the player. Empty list
        if nothing matches. Honest as-of computation — no future leak."""
        full_name = f"{player.get('first_name', '')} {player.get('second_name', '')}".strip()
        if not full_name:
            return []
        history = self._get_player_form(season).get(full_name, [])
        prior = [g for g in history if g['gw'] < gw]
        return prior[-lookback:] if lookback > 0 else prior

    def _signal_starter_probability(self, player: Dict, gw: int, season: str) -> Optional[Dict]:
        """Return {'starts_pct': float, 'sample_size': int} for the player's
        recent starts ratio, or None if not enough data."""
        cfg = CAPTAIN_SCORE_CONFIG['starter_probability']
        window = self._player_form_window(player, gw, season, cfg['lookback_gws'])
        if len(window) < cfg['min_sample']:
            return None
        starts = sum(1 for g in window if g['starts'])
        return {'starts_pct': starts / len(window), 'sample_size': len(window)}

    def _signal_xgi_regression(self, player: Dict, gw: int, season: str) -> Optional[Dict]:
        """Wave 2.5 — return the gap between underlying and actual returns:
        {'gap_per_90', 'xgi_per_90', 'gi_per_90', 'minutes_played'} or None
        when the minutes sample is too thin for regression to be meaningful.

        gap = xgi_per_90 - actual_gi_per_90. Positive → underperforming (regress
        up); negative → overperforming (regress down). Orthogonal to empirical."""
        cfg = CAPTAIN_SCORE_CONFIG['xgi_regression']
        window = self._player_form_window(player, gw, season, cfg['lookback_gws'])
        total_mins = sum(g['minutes'] for g in window)
        if total_mins < cfg['min_minutes']:
            return None
        xgi_per_90 = sum(g['xgi'] for g in window) / total_mins * 90
        gi_per_90 = sum(g.get('gi', 0) for g in window) / total_mins * 90
        return {
            'gap_per_90': xgi_per_90 - gi_per_90,
            'xgi_per_90': xgi_per_90,
            'gi_per_90': gi_per_90,
            'minutes_played': total_mins,
        }

    def _get_season_fixtures(self, season: str) -> Dict[int, Dict[int, List[Dict]]]:
        """Bulk-fetch every fixture for the season, indexed [team_id][gw] →
        list of fixture dicts. ~380 rows per season, cheap, cached.

        Unlike services.fpl_data.get_fixture_difficulty_matrix (which gates
        on `deadline > NOW()` and only returns upcoming GWs), this works for
        historical backtests. (Note: fixtures.team_h_code / team_a_code are
        actually team IDs, not stable codes — confirmed against bootstrap.)
        """
        if season in self._fixtures_cache:
            return self._fixtures_cache[season]
        index: Dict[int, Dict[int, List[Dict]]] = {}
        try:
            rows = db_execute(
                """
                SELECT gameweek, team_h_code, team_a_code,
                       team_h_difficulty, team_a_difficulty
                FROM fixtures
                WHERE season = %s
                """,
                (season,),
            )
            for r in rows:
                gw = r['gameweek']
                h, a = r['team_h_code'], r['team_a_code']
                index.setdefault(h, {}).setdefault(gw, []).append({
                    'gameweek': gw, 'venue': 'H',
                    'opponent_id': a, 'difficulty': r['team_h_difficulty'],
                })
                index.setdefault(a, {}).setdefault(gw, []).append({
                    'gameweek': gw, 'venue': 'A',
                    'opponent_id': h, 'difficulty': r['team_a_difficulty'],
                })
        except Exception as e:
            logger.warning(f'[captain_score] fixtures bulk fetch failed: {e}')
        self._fixtures_cache[season] = index
        return index

    def _signal_fixture(self, player: Dict, gw: int, season: str) -> Optional[Dict]:
        """
        Return {'fixtures': [...], 'is_dgw': bool, 'avg_difficulty': float,
                'all_home': bool} for player's team in (gw, season), or None
        if the team isn't found in the season. An empty 'fixtures' list with
        avg_difficulty=None indicates a blank GW (combiner treats it as
        can't-captain).
        """
        team_id = player.get('team')
        if not team_id:
            return None
        team_fixtures_by_gw = self._get_season_fixtures(season).get(team_id)
        if team_fixtures_by_gw is None:
            return None
        gw_fixtures = team_fixtures_by_gw.get(gw, [])
        if not gw_fixtures:
            return {'fixtures': [], 'is_dgw': False, 'avg_difficulty': None, 'all_home': False}

        difficulties = [fx['difficulty'] for fx in gw_fixtures if fx.get('difficulty') is not None]
        return {
            'fixtures': gw_fixtures,
            'is_dgw': len(gw_fixtures) > 1,
            'avg_difficulty': (sum(difficulties) / len(difficulties)) if difficulties else None,
            'all_home': all(fx.get('venue') == 'H' for fx in gw_fixtures),
        }

    def _signal_end_of_season(self, player: Dict, gw: int) -> Optional[Dict]:
        """
        Wave 1f — return {'in_top_n': bool} if this is a top-N team in a
        late-season GW. Dormant when bootstrap.teams.played == 0 (off-season).
        """
        cfg = CAPTAIN_SCORE_CONFIG['end_of_season']
        if gw <= cfg['gw_threshold']:
            return None
        self._get_bootstrap()
        teams = self._bootstrap.get('teams', [])
        # Dormant when no team has played yet (between seasons / pre-GW1)
        if not any((t.get('played') or 0) > 0 for t in teams):
            return None
        ranked = sorted(
            [t for t in teams if t.get('position')],
            key=lambda t: t['position'],
        )
        top_ids: Set[int] = {t['id'] for t in ranked[:cfg['top_n_teams']]}
        if player.get('team') in top_ids:
            return {'in_top_n': True, 'gw': gw}
        return None

    # -------------------------------------------------------------------------
    # Combiner
    # -------------------------------------------------------------------------

    def _combine(self, empirical: Dict, signals: Dict) -> Dict:
        """Apply config-driven multiplicative adjustments. Returns the
        adjusted block + risk_flags + signals_used."""
        cfg = CAPTAIN_SCORE_CONFIG
        adj_mean = float(empirical.get('mean') or 0)
        adj_ceiling = float(empirical.get('ceiling') or 0)
        adj_floor = float(empirical.get('floor') or 0)
        risk_flags: List[str] = []
        used: Dict = {}

        # penalty_taker
        pk = signals.get('penalty_taker')
        if pk:
            pk_cfg = cfg['penalty_taker'].get(pk['priority'])
            if pk_cfg:
                adj_mean *= pk_cfg['mean_mult']
                adj_ceiling += pk_cfg['ceiling_add']
                used['penalty_taker'] = {
                    'priority': pk['priority'],
                    'mean_mult': pk_cfg['mean_mult'],
                    'ceiling_add': pk_cfg['ceiling_add'],
                }

        # press_conf
        pc = signals.get('press_conf')
        if pc:
            pc_cfg = cfg['press_conf'].get(pc.get('signal'))
            if pc_cfg:
                adj_mean *= pc_cfg['mean_mult']
                if pc_cfg.get('risk_flag'):
                    risk_flags.append(pc_cfg['risk_flag'])
                used['press_conf'] = {
                    'signal': pc.get('signal'),
                    'confidence': pc.get('confidence'),
                    'quote': pc.get('quote'),
                    'mean_mult': pc_cfg['mean_mult'],
                }

        # fixture
        fx = signals.get('fixture')
        if fx:
            fx_cfg = cfg['fixture']
            if not fx.get('fixtures'):
                # Bye / blank GW — can't captain
                adj_mean *= fx_cfg['no_fixture_mult']
                adj_ceiling = 0.0
                risk_flags.append('blank_gw')
                used['fixture'] = {'reason': 'no_fixture', 'mean_mult': fx_cfg['no_fixture_mult']}
            else:
                fdr_mult = 1.0
                if fx.get('avg_difficulty') is not None:
                    # round to nearest int for the discrete weight table
                    rounded = max(1, min(5, round(fx['avg_difficulty'])))
                    fdr_mult = fx_cfg['fdr_weight'].get(rounded, 1.0)
                home_mult = fx_cfg['home_advantage'] if fx.get('all_home') else 1.0
                dgw_mult = fx_cfg['dgw_multiplier'] if fx.get('is_dgw') else 1.0

                total_mult = fdr_mult * home_mult * dgw_mult
                adj_mean *= total_mult
                if fx.get('is_dgw'):
                    adj_ceiling *= dgw_mult
                used['fixture'] = {
                    'avg_difficulty': fx.get('avg_difficulty'),
                    'is_dgw': fx.get('is_dgw'),
                    'all_home': fx.get('all_home'),
                    'total_mult': total_mult,
                }

        # end_of_season
        eos = signals.get('end_of_season')
        if eos:
            eos_cfg = cfg['end_of_season']
            adj_mean *= eos_cfg['mean_mult']
            risk_flags.append(eos_cfg['risk_flag'])
            used['end_of_season'] = {
                'gw': eos.get('gw'),
                'mean_mult': eos_cfg['mean_mult'],
            }

        # Wave 2 v1 — starter probability
        sp = signals.get('starter_probability')
        if sp:
            sp_cfg = cfg['starter_probability']
            mult = 1.0
            flag = None
            for min_pct, band_mult, band_flag in sp_cfg['bands']:
                if sp['starts_pct'] >= min_pct:
                    mult = band_mult
                    flag = band_flag
                    break
            if mult != 1.0:
                adj_mean *= mult
            if flag:
                risk_flags.append(flag)
            used['starter_probability'] = {
                'starts_pct': round(sp['starts_pct'], 3),
                'sample_size': sp['sample_size'],
                'mean_mult': mult,
            }

        # Wave 2.5 — xGI regression-to-mean (gap between underlying & actual)
        xgi = signals.get('xgi_regression')
        if xgi:
            xgi_cfg = cfg['xgi_regression']
            mult = 1.0
            flag = None
            for min_gap, band_mult, band_flag in xgi_cfg['bands']:
                if xgi['gap_per_90'] >= min_gap:
                    mult = band_mult
                    flag = band_flag
                    break
            if mult != 1.0:
                adj_mean *= mult
            if flag:
                risk_flags.append(flag)
            used['xgi_regression'] = {
                'gap_per_90': round(xgi['gap_per_90'], 3),
                'xgi_per_90': round(xgi['xgi_per_90'], 3),
                'gi_per_90': round(xgi['gi_per_90'], 3),
                'minutes_played': xgi['minutes_played'],
                'mean_mult': mult,
            }

        return {
            'adjusted_mean': round(adj_mean, 3),
            'adjusted_ceiling': round(adj_ceiling, 3),
            'adjusted_floor': round(adj_floor, 3),
            'risk_flags': risk_flags,
            'signals_used': used,
        }

    # -------------------------------------------------------------------------
    # Shadow-mode logging — sync insert per score() call, fails open
    # -------------------------------------------------------------------------

    def _log_score(
        self,
        season: str,
        gw: int,
        player_id: int,
        empirical_mean: Optional[float],
        adjusted_mean: float,
        risk_flags: List[str],
        signals_used: Dict,
    ) -> None:
        """Sync insert via the shared pool — avoids per-call SSL handshake."""
        try:
            pool = get_pool()
            conn = pool.getconn()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO captain_score_log
                            (season, gameweek, player_id, empirical_mean,
                             adjusted_mean, risk_flags, signals_used)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            season, gw, player_id,
                            empirical_mean, adjusted_mean,
                            risk_flags or None,
                            psycopg2.extras.Json(signals_used) if signals_used else None,
                        ),
                    )
                conn.commit()
            finally:
                # End any open (possibly aborted) transaction before the
                # connection re-enters the shared pool.
                try:
                    conn.rollback()
                except Exception:
                    pass
                pool.putconn(conn)
        except Exception as e:
            logger.warning(f'[captain_score] shadow log insert failed: {e}')

    def _log_scores_batch(self, log_rows: List[tuple]) -> None:
        """Batch insert for rank_candidates() — N rows in a single round-trip."""
        if not log_rows:
            return
        try:
            pool = get_pool()
            conn = pool.getconn()
            try:
                with conn.cursor() as cur:
                    psycopg2.extras.execute_batch(
                        cur,
                        """
                        INSERT INTO captain_score_log
                            (season, gameweek, player_id, empirical_mean,
                             adjusted_mean, risk_flags, signals_used)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        log_rows,
                        page_size=100,
                    )
                conn.commit()
            finally:
                # End any open (possibly aborted) transaction before the
                # connection re-enters the shared pool.
                try:
                    conn.rollback()
                except Exception:
                    pass
                pool.putconn(conn)
        except Exception as e:
            logger.warning(f'[captain_score] shadow log batch failed: {e}')

    # -------------------------------------------------------------------------
    # Public API
    # -------------------------------------------------------------------------

    def _score_one(self, player_id: int, gw: int, season: str) -> Optional[tuple]:
        """Compute a single score, returning (CaptainScore, log_row_tuple) or
        None. The log row is returned for the caller to batch/insert."""
        player = self._get_player(player_id)
        if not player:
            return None
        if player.get('element_type') not in self.SCOPE_ELEMENT_TYPES:
            return None

        # Empirical computed AS OF the target GW so no future-leak. Critical
        # for honest historical backtests; in live scoring it makes no
        # difference (all data is already prior).
        empirical = self._get_empirical_as_of(player, gw, season)
        if not empirical:
            return None

        signals = {
            'penalty_taker': self._signal_penalty_taker(player, season),
            'press_conf': self._signal_press_conf(player, gw, season),
            'fixture': self._signal_fixture(player, gw, season),
            'end_of_season': self._signal_end_of_season(player, gw),
            'starter_probability': self._signal_starter_probability(player, gw, season),
            'xgi_regression': self._signal_xgi_regression(player, gw, season),
        }
        signals = {k: v for k, v in signals.items() if v is not None}

        combined = self._combine(empirical, signals)
        empirical_mean = float(empirical.get('mean') or 0)
        delta_pct = (
            (combined['adjusted_mean'] - empirical_mean) / empirical_mean * 100
            if empirical_mean > 0 else 0.0
        )

        score = CaptainScore(
            player_id=player_id,
            player_name=player.get('web_name') or str(player_id),
            empirical=empirical,
            adjusted_mean=combined['adjusted_mean'],
            adjusted_ceiling=combined['adjusted_ceiling'],
            adjusted_floor=combined['adjusted_floor'],
            risk_flags=combined['risk_flags'],
            signals_used=combined['signals_used'],
            delta_pct=round(delta_pct, 2),
        )

        log_row = (
            season, gw, player_id,
            empirical_mean, combined['adjusted_mean'],
            combined['risk_flags'] or None,
            psycopg2.extras.Json(combined['signals_used']) if combined['signals_used'] else None,
        )
        return score, log_row

    def score(self, player_id: int, gw: int, season: str) -> Optional[CaptainScore]:
        """
        Score a single player as a captain candidate for (gw, season).
        Returns None if the player has no empirical distribution or is
        outside the v1 position scope (MID + FWD).
        """
        result = self._score_one(player_id, gw, season)
        if result is None:
            return None
        score, log_row = result
        # Sync insert via pool for standalone calls
        self._log_scores_batch([log_row])
        return score

    def rank_candidates(
        self,
        player_ids: List[int],
        gw: int,
        season: str,
        sort_by: str = 'adjusted_mean',
    ) -> List[CaptainScore]:
        """
        Score a batch of candidates and return them sorted (descending) by
        adjusted_mean (default), adjusted_ceiling, or adjusted_floor.

        Shadow log inserts are batched into a single round-trip at the end.
        """
        if sort_by not in {'adjusted_mean', 'adjusted_ceiling', 'adjusted_floor'}:
            sort_by = 'adjusted_mean'

        scored: List[CaptainScore] = []
        log_rows: List[tuple] = []
        for pid in player_ids:
            result = self._score_one(pid, gw, season)
            if result is None:
                continue
            score, log_row = result
            scored.append(score)
            log_rows.append(log_row)

        self._log_scores_batch(log_rows)
        scored.sort(key=lambda s: getattr(s, sort_by), reverse=True)
        return scored


# Singleton
_instance: Optional[CaptainScoreService] = None


def get_captain_score_service() -> CaptainScoreService:
    global _instance
    if _instance is None:
        _instance = CaptainScoreService()
    return _instance
