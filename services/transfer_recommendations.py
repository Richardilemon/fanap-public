"""
Transfer Recommendation Service
AI-powered transfer suggestions personalized by Manager DNA archetype
"""
import os
import time
import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from datetime import datetime

from services.fpl_data import get_fpl_service
from services.manager_dna import get_dna_service
from services.season import get_current_season

logger = logging.getLogger(__name__)
from scripts.fpl_api_client import FPLAPIClient


# Cache for recommendations
_rec_cache = {}
_rec_cache_time = {}
REC_CACHE_TTL = 300  # 5 minutes


@dataclass
class RecommendationFactor:
    """A single factor contributing to a recommendation score"""
    name: str
    value: float
    weight: float
    description: str


@dataclass
class TransferOutCandidate:
    """A player recommended to sell"""
    player_id: int
    player_name: str
    team: str
    position: str
    price: float
    score: float  # 0-100, lower = better to sell
    factors: List[RecommendationFactor] = field(default_factory=list)
    fixtures: List[Dict] = field(default_factory=list)
    form: float = 0.0
    minutes_pct: float = 0.0
    ownership: float = 0.0
    chance_of_playing: Optional[int] = None
    news: str = ""


@dataclass
class TransferInCandidate:
    """A player recommended to buy"""
    player_id: int
    player_name: str
    team: str
    position: str
    price: float
    form: float
    ownership: float
    predicted_pts: float
    score: float  # 0-100, higher = better to buy
    factors: List[RecommendationFactor] = field(default_factory=list)
    fixtures: List[Dict] = field(default_factory=list)
    points_per_million: float = 0.0
    total_points: int = 0


@dataclass
class TransferPair:
    """A recommended OUT + IN combination"""
    out_player: TransferOutCandidate
    in_player: TransferInCandidate
    pair_score: float
    net_cost: float  # positive = costs money from bank
    budget_after: float
    explanation: str


@dataclass
class TransferRecommendation:
    """Complete transfer recommendation response"""
    top_outs: List[TransferOutCandidate]
    top_ins_by_position: Dict[str, List[TransferInCandidate]]
    recommended_pairs: List[TransferPair]
    multi_transfer_combos: List[List[TransferPair]]
    free_transfers: int
    bank: float
    dna_archetype: Optional[str]
    horizon_gws: int = 5


class TransferRecommendationService:
    """Service for generating personalized transfer recommendations"""

    # DNA archetype weight modifiers
    DNA_MODIFIERS = {
        'form_chaser': {
            'form_weight': 1.5,
            'fixture_weight': 0.8,
            'ownership_boost_threshold': None,  # No special ownership preference
        },
        'fixture_trader': {
            'form_weight': 0.8,
            'fixture_weight': 1.5,
            'ownership_boost_threshold': None,
        },
        'contrarian': {
            'form_weight': 1.0,
            'fixture_weight': 1.0,
            'ownership_boost_threshold': 15,  # Boost players <15% owned
            'ownership_penalty_threshold': 20,  # Penalize players >20% owned
        },
        'template_follower': {
            'form_weight': 1.0,
            'fixture_weight': 1.0,
            'ownership_boost_threshold': 20,  # Boost players >20% owned (inverted)
        },
        'aggressive_trader': {
            'form_weight': 1.2,
            'fixture_weight': 1.2,
            'multi_transfer_bonus': 1.3,  # Score multi-transfer combos higher
        },
        'balanced': {
            'form_weight': 1.0,
            'fixture_weight': 1.0,
        },
        'reactive_manager': {
            'form_weight': 1.3,
            'fixture_weight': 0.9,
        },
        'set_and_forget': {
            'form_weight': 0.9,
            'fixture_weight': 1.1,
        },
    }

    def __init__(self):
        self.fpl_client = FPLAPIClient()
        self.fpl_service = get_fpl_service()

    def get_recommendations(
        self,
        team_id: int,
        dna_profile: Optional[Dict] = None,
        horizon_gws: int = 5,
        force_refresh: bool = False,
        user_id: Optional[int] = None,
        current_gw: Optional[int] = None,
        jwt_token: Optional[str] = None
    ) -> Optional[TransferRecommendation]:
        """
        Main entry point - returns TransferRecommendation for a team.

        Args:
            team_id: FPL team ID
            dna_profile: Manager DNA profile (optional, for personalization)
            horizon_gws: Number of gameweeks to consider for fixtures
            force_refresh: Bypass cache if True
        """
        cache_key = f"transfer_recs_{team_id}"

        # Check cache
        if not force_refresh:
            now = time.time()
            if cache_key in _rec_cache and now - _rec_cache_time.get(cache_key, 0) < REC_CACHE_TTL:
                return _rec_cache[cache_key]

        try:
            # Get current gameweek
            current_gw = self.fpl_service.get_current_gameweek()

            # Get bootstrap first so we can detect if current GW is finished
            bootstrap = self.fpl_client.get_bootstrap_static()
            if not bootstrap:
                return None

            # Try authenticated endpoint first — always reflects live pending squad
            picks_data = None
            if jwt_token:
                try:
                    auth_client = FPLAPIClient()
                    auth_client.jwt_token = jwt_token
                    auth_client.logged_in = True
                    picks_data = auth_client.get_my_team(team_id)
                except Exception:
                    logger.warning("authenticated my-team fetch failed; using public picks", exc_info=True)
                    picks_data = None

            # Fall back to public API with pending-picks logic
            if not picks_data or not picks_data.get('picks'):
                current_event = next((e for e in bootstrap.get('events', []) if e['id'] == current_gw), None)
                gw_finished = current_event and current_event.get('finished', False)
                picks_data = self.fpl_client.get_team_picks(team_id, current_gw)
                if gw_finished:
                    next_picks = self.fpl_client.get_team_picks(team_id, current_gw + 1)
                    if next_picks and next_picks.get('picks'):
                        picks_data = next_picks

            if not picks_data:
                return None

            picks = picks_data.get('picks', [])
            # my-team/ auth endpoint stores bank under transfers.bank;
            # public event picks endpoint stores it under entry_history.bank
            entry_history = picks_data.get('entry_history', {})
            transfers_info = picks_data.get('transfers', {})
            raw_bank = entry_history.get('bank') or transfers_info.get('bank', 0)
            bank = raw_bank / 10  # Convert to millions

            # Get free transfers
            ft_info = self.fpl_client.get_free_transfers(team_id)
            free_transfers = ft_info.get('remaining_transfers', 1)

            players_map = {p['id']: p for p in bootstrap.get('elements', [])}
            teams_map = {t['id']: t for t in bootstrap.get('teams', [])}
            positions_map = {1: 'GK', 2: 'DEF', 3: 'MID', 4: 'FWD'}

            # Get FDR matrix
            fdr_matrix = self.fpl_service.get_fixture_difficulty_matrix(horizon_gws)
            team_fixtures_map = {}
            for team_data in fdr_matrix.get('teams', []):
                short_name = team_data.get('short_name', '')
                team_fixtures_map[short_name] = team_data.get('fixtures', [])[:horizon_gws]

            # Load penalty takers (web_name fragments → priority)
            penalty_takers = {}
            try:
                import psycopg2
                conn_pk = psycopg2.connect(os.environ.get("DATABASE_URL"), sslmode="require")
                with conn_pk.cursor() as cur:
                    cur.execute(
                        "SELECT player_name, priority FROM penalty_takers WHERE season = %s",
                        (get_current_season(),),
                    )
                    for name, priority in cur.fetchall():
                        penalty_takers[name.lower()] = priority
                conn_pk.close()
            except Exception:
                logger.warning("penalty takers lookup failed", exc_info=True)

            # Load player probability distributions (player_id → dist dict)
            prob_distributions = {}
            try:
                from services.player_probability import get_all_distributions
                prob_distributions = get_all_distributions()
            except Exception:
                logger.warning("player probability distributions unavailable", exc_info=True)

            # Get DNA archetype for personalization
            archetype = None
            if dna_profile:
                archetype = dna_profile.get('manager_archetype', 'balanced')

            dna_modifiers = self.DNA_MODIFIERS.get(archetype or 'balanced', self.DNA_MODIFIERS['balanced'])

            # Build current squad with scores
            squad = []
            for pick in picks:
                player_id = pick['element']
                player = players_map.get(player_id, {})
                team_info = teams_map.get(player.get('team'), {})
                team_short = team_info.get('short_name', '???')

                squad.append({
                    'player_id': player_id,
                    'player': player,
                    'team_short': team_short,
                    'position': positions_map.get(player.get('element_type'), '???'),
                    'is_captain': pick.get('is_captain', False),
                    'is_vice': pick.get('is_vice_captain', False),
                    'multiplier': pick.get('multiplier', 1),
                    'fixtures': team_fixtures_map.get(team_short, []),
                })

            # Analyze squad for OUT candidates
            out_candidates = self._analyze_squad_for_outs(squad, dna_modifiers, positions_map)

            # Check knee-jerk risk for each out candidate
            if user_id and current_gw:
                try:
                    from services.manager_dna import get_dna_service
                    dna_svc = get_dna_service()
                    for candidate in out_candidates:
                        risk = dna_svc.check_knee_jerk_risk(
                            user_id, candidate.player_id, current_gw, get_current_season()
                        )
                        if risk.get('warning'):
                            candidate.news = (risk['warning'] + ' ' + candidate.news).strip()
                except Exception:
                    logger.warning("knee-jerk risk check failed", exc_info=True)

            # Find IN candidates by position
            in_candidates_by_position = {}
            for position in ['GK', 'DEF', 'MID', 'FWD']:
                # Get max price based on bank + cheapest player in that position
                squad_in_pos = [s for s in squad if s['position'] == position]
                if squad_in_pos:
                    max_sellable = max(s['player'].get('now_cost', 0) / 10 for s in squad_in_pos)
                    max_price = bank + max_sellable + 0.5  # Small buffer
                else:
                    max_price = bank + 15.0  # Fallback

                in_candidates = self._find_transfer_in_candidates(
                    position=position,
                    max_price=max_price,
                    team_fixtures_map=team_fixtures_map,
                    dna_modifiers=dna_modifiers,
                    bootstrap=bootstrap,
                    current_squad_ids=[s['player_id'] for s in squad],
                    penalty_takers=penalty_takers,
                    prob_distributions=prob_distributions,
                )
                in_candidates_by_position[position] = in_candidates

            # Apply availability signals (fail-safe — no effect if service is unavailable)
            try:
                from services.press_conferences import get_press_conference_service
                from scripts.utils.infer_season import infer_season
                pc_service = get_press_conference_service()
                signals = pc_service.get_signals(current_gw, infer_season())
                if signals:
                    for pos, candidates in in_candidates_by_position.items():
                        filtered = []
                        for candidate in candidates:
                            sig = signals.get(candidate.player_name)
                            if not sig:
                                filtered.append(candidate)
                                continue
                            if sig['signal'] in ('injured', 'suspended') and sig['confidence'] >= 0.7:
                                continue  # exclude
                            elif sig['signal'] == 'doubt':
                                candidate.score *= (1.0 - sig['confidence'] * 0.4)
                                filtered.append(candidate)
                            elif sig['signal'] == 'rotation_risk':
                                candidate.score *= 0.75
                                filtered.append(candidate)
                            else:
                                filtered.append(candidate)
                        in_candidates_by_position[pos] = sorted(filtered, key=lambda x: x.score, reverse=True)
            except Exception:
                # signals unavailable — carry on unchanged
                logger.warning("press-conference signals unavailable for transfer candidates", exc_info=True)

            # Create transfer pairs
            recommended_pairs = self._create_transfer_pairs(
                out_candidates,
                in_candidates_by_position,
                bank,
                dna_modifiers
            )

            # Generate multi-transfer combos if 2+ FTs
            multi_combos = []
            if free_transfers >= 2 and len(recommended_pairs) >= 2:
                multi_combos = self._generate_multi_transfer_combos(
                    recommended_pairs,
                    bank,
                    dna_modifiers
                )

            recommendation = TransferRecommendation(
                top_outs=out_candidates[:5],
                top_ins_by_position=in_candidates_by_position,
                recommended_pairs=recommended_pairs[:5],
                multi_transfer_combos=multi_combos[:3],
                free_transfers=free_transfers,
                bank=bank,
                dna_archetype=archetype,
                horizon_gws=horizon_gws
            )

            # Cache result
            _rec_cache[cache_key] = recommendation
            _rec_cache_time[cache_key] = time.time()

            return recommendation

        except Exception as e:
            print(f"[ERROR] Transfer recommendations failed: {e}")
            import traceback
            traceback.print_exc()
            return None

    def _analyze_squad_for_outs(
        self,
        squad: List[Dict],
        dna_modifiers: Dict,
        positions_map: Dict
    ) -> List[TransferOutCandidate]:
        """Score current players for sell potential"""
        out_candidates = []

        for player_data in squad:
            player = player_data['player']
            player_id = player_data['player_id']
            fixtures = player_data['fixtures']

            # Skip if no player data
            if not player:
                continue

            factors = []

            # Form penalty (0-25 points deducted)
            form = float(player.get('form', 0))
            form_penalty = ((6 - min(form, 6)) / 6) * 25
            form_weight = dna_modifiers.get('form_weight', 1.0)
            weighted_form_penalty = form_penalty * form_weight
            factors.append(RecommendationFactor(
                name='form',
                value=form,
                weight=form_weight,
                description=f"Form: {form:.1f}" + (" (poor)" if form < 4 else " (good)" if form > 5 else "")
            ))

            # Fixture penalty (0-25 points deducted, reduced for DGW players)
            avg_fdr = sum(f.get('difficulty', 3) for f in fixtures[:5]) / max(len(fixtures[:5]), 1)
            fixture_penalty = (avg_fdr / 5) * 25
            # Reduce sell pressure for DGW players (more games = more chances)
            dgw_count = sum(1 for f in fixtures[:5] if f.get('fixture_count', 1) > 1)
            if dgw_count:
                fixture_penalty *= max(0.5, 1 - dgw_count * 0.2)
            fixture_weight = dna_modifiers.get('fixture_weight', 1.0)
            weighted_fixture_penalty = fixture_penalty * fixture_weight
            dgw_note = f", {dgw_count} DGW" if dgw_count else ""
            factors.append(RecommendationFactor(
                name='fixtures',
                value=avg_fdr,
                weight=fixture_weight,
                description=f"Avg FDR: {avg_fdr:.1f}{dgw_note}" + (" (tough)" if avg_fdr > 3.5 else " (easy)" if avg_fdr < 2.5 else "")
            ))

            # Value penalty (0-20 points) - price vs points output
            price = player.get('now_cost', 0) / 10
            total_points = player.get('total_points', 0)
            expected_value = price * 15  # Rough expectation: 15 pts per million
            value_ratio = total_points / max(expected_value, 1)
            value_penalty = max(0, (1 - value_ratio) * 20)
            factors.append(RecommendationFactor(
                name='value',
                value=value_ratio,
                weight=1.0,
                description=f"Value: {value_ratio:.1f}x expected" + (" (underperforming)" if value_ratio < 0.8 else "")
            ))

            # Injury penalty (0-15 points deducted)
            chance_of_playing = player.get('chance_of_playing_next_round')
            if chance_of_playing is not None and chance_of_playing < 100:
                injury_penalty = ((100 - chance_of_playing) / 100) * 15
            else:
                injury_penalty = 0
            if chance_of_playing is not None and chance_of_playing < 100:
                factors.append(RecommendationFactor(
                    name='injury',
                    value=chance_of_playing,
                    weight=1.0,
                    description=f"Playing chance: {chance_of_playing}%"
                ))

            # Rotation penalty (0-15 points) - based on average minutes
            minutes = player.get('minutes', 0)
            # Use minutes / expected minutes (90 * events played)
            events_played = len([e for e in player.get('history', [])]) if player.get('history') else 1
            # Fallback: estimate from total points
            if total_points > 0:
                estimated_games = max(1, total_points / 5)  # Rough: 5 pts per game average
                avg_minutes = minutes / estimated_games if estimated_games > 0 else 0
            else:
                avg_minutes = 90  # Assume full if no data

            rotation_penalty = max(0, ((90 - avg_minutes) / 90) * 15) if avg_minutes < 70 else 0
            if rotation_penalty > 0:
                factors.append(RecommendationFactor(
                    name='rotation',
                    value=avg_minutes,
                    weight=1.0,
                    description=f"Rotation risk: avg {avg_minutes:.0f} mins"
                ))

            # Calculate total OUT score (lower = better to sell)
            out_score = 100 - (
                weighted_form_penalty +
                weighted_fixture_penalty +
                value_penalty +
                injury_penalty +
                rotation_penalty
            )
            out_score = max(0, min(100, out_score))

            out_candidates.append(TransferOutCandidate(
                player_id=player_id,
                player_name=player.get('web_name', 'Unknown'),
                team=player_data['team_short'],
                position=player_data['position'],
                price=price,
                score=round(out_score, 1),
                factors=factors,
                fixtures=fixtures[:5],
                form=form,
                minutes_pct=avg_minutes / 90 * 100 if avg_minutes else 0,
                ownership=float(player.get('selected_by_percent', 0)),
                chance_of_playing=chance_of_playing,
                news=player.get('news', '')
            ))

        # Sort by score ascending (lowest = best to sell)
        out_candidates.sort(key=lambda x: x.score)
        return out_candidates

    def _find_transfer_in_candidates(
        self,
        position: str,
        max_price: float,
        team_fixtures_map: Dict,
        dna_modifiers: Dict,
        bootstrap: Dict,
        current_squad_ids: List[int],
        penalty_takers: Dict = None,
        prob_distributions: Dict = None,
    ) -> List[TransferInCandidate]:
        """Find and score buy targets by position"""
        players = bootstrap.get('elements', [])
        teams_map = {t['id']: t for t in bootstrap.get('teams', [])}
        positions_map = {1: 'GK', 2: 'DEF', 3: 'MID', 4: 'FWD'}
        pos_to_element_type = {'GK': 1, 'DEF': 2, 'MID': 3, 'FWD': 4}

        # Build opponent defensive strength map: short_name → {home, away}
        # Lower strength = harder defence (bootstrap scale ~1000–1400)
        team_defence_map = {
            t['short_name']: {
                'home': t.get('strength_defence_home', 1200),
                'away': t.get('strength_defence_away', 1200),
            }
            for t in bootstrap.get('teams', [])
            if t.get('short_name')
        }
        all_strengths = [
            v for t in team_defence_map.values() for v in (t['home'], t['away'])
        ]
        min_strength = min(all_strengths) if all_strengths else 1000
        max_strength = max(all_strengths) if all_strengths else 1400

        element_type = pos_to_element_type.get(position)
        if not element_type:
            return []

        candidates = []

        for player in players:
            # Filter by position
            if player.get('element_type') != element_type:
                continue

            # Skip players already in squad
            if player['id'] in current_squad_ids:
                continue

            # Skip unavailable players
            if player.get('status') not in ['a', 'd', None]:  # available or doubtful
                continue

            price = player.get('now_cost', 0) / 10
            if price > max_price:
                continue

            team_info = teams_map.get(player.get('team'), {})
            team_short = team_info.get('short_name', '???')
            fixtures = team_fixtures_map.get(team_short, [])

            # Calculate IN score
            factors = []

            # Form score (0-20 points)
            form = float(player.get('form', 0))
            form_score = (form / 8) * 20  # Normalize form (max ~8)
            form_weight = dna_modifiers.get('form_weight', 1.0)
            weighted_form_score = form_score * form_weight
            factors.append(RecommendationFactor(
                name='form',
                value=form,
                weight=form_weight,
                description=f"Form: {form:.1f}"
            ))

            # Predicted points (0-25 points)
            predicted_pts = self._calculate_predicted_points(player, fixtures[:5])
            predicted_score = min(25, (predicted_pts / 30) * 25)  # Normalize to ~30 pts max over 5 GWs
            factors.append(RecommendationFactor(
                name='predicted_pts',
                value=predicted_pts,
                weight=1.0,
                description=f"Predicted: {predicted_pts:.1f} pts (5 GW)"
            ))

            # Fixture score (0-25 points, DGW boosted)
            avg_fdr = sum(f.get('difficulty', 3) for f in fixtures[:5]) / max(len(fixtures[:5]), 1)
            fixture_score = ((5 - avg_fdr) / 4) * 25
            # Bonus for DGW: extra games = more point opportunities
            dgw_count = sum(1 for f in fixtures[:5] if f.get('fixture_count', 1) > 1)
            if dgw_count:
                fixture_score = min(25, fixture_score * (1 + dgw_count * 0.15))

            # Opponent defensive strength modifier (±5 points)
            strength_modifiers = []
            for fix in fixtures[:5]:
                opp = fix.get('opponent', '')
                venue = fix.get('venue', '')
                opp_defence = team_defence_map.get(opp)
                if not opp_defence or max_strength == min_strength:
                    continue
                # If player's team is home (venue='H'), opponent is away → use their away defence strength
                if venue == 'H':
                    opp_strength = opp_defence['away']
                elif venue == 'A':
                    opp_strength = opp_defence['home']
                else:
                    # DGW or unknown — use average
                    opp_strength = (opp_defence['home'] + opp_defence['away']) / 2
                # Normalise: 1.0 = easiest opponent, 0.0 = hardest
                norm_strength = (max_strength - opp_strength) / (max_strength - min_strength)
                strength_modifiers.append((norm_strength - 0.5) * 10)  # -5 to +5

            avg_strength_modifier = sum(strength_modifiers) / len(strength_modifiers) if strength_modifiers else 0
            avg_strength_modifier = max(-5, min(5, avg_strength_modifier))
            fixture_score = max(0, fixture_score + avg_strength_modifier)

            fixture_weight = dna_modifiers.get('fixture_weight', 1.0)
            weighted_fixture_score = fixture_score * fixture_weight
            dgw_note = f", {dgw_count} DGW" if dgw_count else ""
            strength_note = f" | Opp def: {avg_strength_modifier:+.1f}" if avg_strength_modifier != 0 else ""
            factors.append(RecommendationFactor(
                name='fixtures',
                value=avg_fdr,
                weight=fixture_weight,
                description=f"Avg FDR: {avg_fdr:.1f}{dgw_note}{strength_note}"
            ))

            # Value score (0-15 points) - points per million
            total_points = player.get('total_points', 0)
            points_per_million = total_points / max(price, 4.0)
            value_score = min(15, (points_per_million / 20) * 15)  # Normalize to ~20 pts/m max
            factors.append(RecommendationFactor(
                name='value',
                value=points_per_million,
                weight=1.0,
                description=f"Value: {points_per_million:.1f} pts/£m"
            ))

            # Ownership modifier (0-15 points, DNA-adjusted)
            ownership = float(player.get('selected_by_percent', 0))
            ownership_score = self._calculate_ownership_score(ownership, dna_modifiers)
            if ownership_score != 7.5:  # Only add if meaningful
                factors.append(RecommendationFactor(
                    name='ownership',
                    value=ownership,
                    weight=1.0,
                    description=f"Ownership: {ownership:.1f}%" + (
                        " (differential)" if ownership < 10 else
                        " (template)" if ownership > 20 else ""
                    )
                ))

            # Penalty taker bonus
            pk_bonus = 0.0
            if penalty_takers:
                web_name_lower = player.get('web_name', '').lower()
                for pk_name, pk_priority in penalty_takers.items():
                    if set(web_name_lower.split()) & set(pk_name.split()):
                        pk_bonus = 8.0 if pk_priority == 1 else 3.0
                        factors.append(RecommendationFactor(
                            name='penalty_taker',
                            value=pk_priority,
                            weight=1.0,
                            description=f"Penalty taker (priority {pk_priority})"
                        ))
                        break

            # Ceiling bonus + blank risk penalty (MID/FWD only, from probability distributions)
            ceiling_bonus = 0.0
            blank_penalty = 0.0
            if position in ('MID', 'FWD') and prob_distributions:
                dist = prob_distributions.get(player['id'])
                if dist:
                    ceiling = dist.get('ceiling', 0)
                    p_blank = dist.get('p_blank', 0)
                    ceiling_bonus = min(8.0, ceiling / 18 * 8)
                    blank_penalty = p_blank * 10
                    factors.append(RecommendationFactor(
                        name='probability',
                        value=ceiling_bonus - blank_penalty,
                        weight=1.0,
                        description=f"Ceiling: {ceiling:.0f} pts | Blank risk: {p_blank:.0%}"
                    ))

            # Rotation risk penalty (same estimation as OUT scoring — avg mins from total_points proxy)
            rotation_penalty = 0.0
            minutes = player.get('minutes', 0)
            total_points_val = player.get('total_points', 0)
            if total_points_val > 0:
                estimated_games = max(1, total_points_val / 5)
                avg_minutes = minutes / estimated_games
            else:
                avg_minutes = 90  # Assume full if no data
            if avg_minutes < 70:
                rotation_penalty = max(0, ((90 - avg_minutes) / 90) * 10)
                factors.append(RecommendationFactor(
                    name='rotation',
                    value=avg_minutes,
                    weight=1.0,
                    description=f"Rotation risk: avg {avg_minutes:.0f} mins/game"
                ))

            # Calculate total IN score (higher = better to buy)
            in_score = (
                weighted_form_score +
                predicted_score +
                weighted_fixture_score +
                value_score +
                ownership_score +
                pk_bonus +
                ceiling_bonus -
                blank_penalty -
                rotation_penalty
            )
            in_score = max(0, min(100, in_score))

            candidates.append(TransferInCandidate(
                player_id=player['id'],
                player_name=player.get('web_name', 'Unknown'),
                team=team_short,
                position=position,
                price=price,
                form=form,
                ownership=ownership,
                predicted_pts=round(predicted_pts, 1),
                score=round(in_score, 1),
                factors=factors,
                fixtures=fixtures[:5],
                points_per_million=round(points_per_million, 1),
                total_points=total_points
            ))

        # Sort by score descending (highest = best to buy)
        candidates.sort(key=lambda x: x.score, reverse=True)
        return candidates[:10]  # Top 10 per position

    def _calculate_predicted_points(self, player: Dict, fixtures: List[Dict]) -> float:
        """Calculate predicted points based on PPG × FDR multiplier × price tier multiplier, with DGW bonus"""
        form = float(player.get('form', 0))
        if not form or not fixtures:
            return 0

        from services.prediction_feedback import get_fdr_multiplier, get_price_tier_multiplier

        ppg = form  # Form is essentially PPG over recent games
        price = player.get('now_cost', 0) / 10
        pt_mult = get_price_tier_multiplier(price)
        predicted_total = 0

        for fix in fixtures:
            fdr = fix.get('difficulty', 3)
            games = fix.get('fixture_count', 1)
            # Dynamic FDR multiplier from prediction feedback loop
            multiplier = get_fdr_multiplier(fdr)
            # DGW: multiply by number of games (2 games = ~2x opportunity)
            # Apply a 0.85 factor per extra game to account for fatigue/rotation risk
            if games > 1:
                dgw_multiplier = 1 + (games - 1) * 0.85
                predicted_total += ppg * multiplier * pt_mult * dgw_multiplier
            else:
                predicted_total += ppg * multiplier * pt_mult

        return predicted_total

    def _calculate_ownership_score(self, ownership: float, dna_modifiers: Dict) -> float:
        """Calculate ownership score based on DNA archetype"""
        base_score = 7.5  # Neutral

        boost_threshold = dna_modifiers.get('ownership_boost_threshold')
        penalty_threshold = dna_modifiers.get('ownership_penalty_threshold')

        if boost_threshold is not None:
            # Contrarian: boost low ownership
            if penalty_threshold is not None:
                # Full contrarian mode
                if ownership < boost_threshold:
                    base_score += (boost_threshold - ownership) / boost_threshold * 7.5
                elif ownership > penalty_threshold:
                    base_score -= (ownership - penalty_threshold) / 80 * 7.5
            else:
                # Template follower: boost high ownership
                if ownership > boost_threshold:
                    base_score += (ownership - boost_threshold) / 80 * 7.5

        return max(0, min(15, base_score))

    def _create_transfer_pairs(
        self,
        out_candidates: List[TransferOutCandidate],
        in_candidates_by_position: Dict[str, List[TransferInCandidate]],
        bank: float,
        dna_modifiers: Dict
    ) -> List[TransferPair]:
        """Match OUT + IN considering budget and position"""
        pairs = []

        for out_player in out_candidates[:8]:  # Consider top 8 outs
            position = out_player.position
            in_candidates = in_candidates_by_position.get(position, [])

            for in_player in in_candidates[:5]:  # Consider top 5 ins per position
                net_cost = in_player.price - out_player.price
                budget_after = bank - net_cost

                # Skip if can't afford
                if budget_after < -0.1:  # Small tolerance for rounding
                    continue

                # Skip same team (3-player limit might be violated)
                if out_player.team == in_player.team:
                    continue

                # Calculate pair score
                # Higher OUT score means player is worth keeping, so invert
                out_contribution = (100 - out_player.score) / 100  # 0-1, higher = better to sell
                in_contribution = in_player.score / 100  # 0-1, higher = better to buy

                pair_score = (out_contribution * 40 + in_contribution * 60)  # Weight IN more
                pair_score = round(pair_score * 100, 1)

                # Generate explanation
                explanation = self._generate_pair_explanation(out_player, in_player, dna_modifiers)

                pairs.append(TransferPair(
                    out_player=out_player,
                    in_player=in_player,
                    pair_score=pair_score,
                    net_cost=round(net_cost, 1),
                    budget_after=round(budget_after, 1),
                    explanation=explanation
                ))

        # Sort by pair score descending
        pairs.sort(key=lambda x: x.pair_score, reverse=True)
        return pairs

    def _generate_pair_explanation(
        self,
        out_player: TransferOutCandidate,
        in_player: TransferInCandidate,
        dna_modifiers: Dict
    ) -> str:
        """Generate human-readable explanation for a transfer pair"""
        reasons = []

        # OUT reasons
        if out_player.form < 4:
            reasons.append(f"{out_player.player_name} has poor form ({out_player.form:.1f})")

        out_avg_fdr = sum(f.get('difficulty', 3) for f in out_player.fixtures[:3]) / max(len(out_player.fixtures[:3]), 1)
        if out_avg_fdr > 3.5:
            reasons.append(f"{out_player.player_name} faces tough fixtures")

        if out_player.chance_of_playing is not None and out_player.chance_of_playing < 75:
            reasons.append(f"{out_player.player_name} has injury concerns ({out_player.chance_of_playing}%)")

        # IN reasons
        if in_player.form > 5:
            reasons.append(f"{in_player.player_name} is in great form ({in_player.form:.1f})")

        in_avg_fdr = sum(f.get('difficulty', 3) for f in in_player.fixtures[:3]) / max(len(in_player.fixtures[:3]), 1)
        if in_avg_fdr < 2.5:
            reasons.append(f"{in_player.player_name} has easy fixtures")

        if in_player.ownership < 10:
            reasons.append(f"{in_player.player_name} is a differential ({in_player.ownership:.1f}%)")

        if not reasons:
            reasons.append(f"Upgrade {out_player.position} with better underlying stats")

        return ". ".join(reasons[:2]) + "."

    def _generate_multi_transfer_combos(
        self,
        pairs: List[TransferPair],
        bank: float,
        dna_modifiers: Dict
    ) -> List[List[TransferPair]]:
        """Generate multi-transfer combinations for managers with 2+ FTs"""
        combos = []
        multi_bonus = dna_modifiers.get('multi_transfer_bonus', 1.0)

        # Try combining top pairs that don't conflict
        for i, pair1 in enumerate(pairs[:6]):
            for pair2 in pairs[i+1:8]:
                # Check no player overlap
                if (pair1.out_player.player_id == pair2.out_player.player_id or
                    pair1.in_player.player_id == pair2.in_player.player_id or
                    pair1.out_player.player_id == pair2.in_player.player_id or
                    pair1.in_player.player_id == pair2.out_player.player_id):
                    continue

                # Check budget
                total_cost = pair1.net_cost + pair2.net_cost
                if bank - total_cost < -0.1:
                    continue

                # Check not bringing in two from same team
                if pair1.in_player.team == pair2.in_player.team:
                    continue

                # Score the combo
                combo_score = (pair1.pair_score + pair2.pair_score) / 2 * multi_bonus
                combos.append({
                    'pairs': [pair1, pair2],
                    'score': combo_score,
                    'total_cost': total_cost
                })

        # Sort by combo score
        combos.sort(key=lambda x: x['score'], reverse=True)
        return [c['pairs'] for c in combos[:3]]


# Singleton instance
_rec_service = None


def get_recommendation_service() -> TransferRecommendationService:
    """Get singleton instance of TransferRecommendationService"""
    global _rec_service
    if _rec_service is None:
        _rec_service = TransferRecommendationService()
    return _rec_service


def clear_recommendation_cache(team_id: int = None):
    """Clear recommendation cache, optionally for specific team"""
    global _rec_cache, _rec_cache_time
    if team_id:
        cache_key = f"transfer_recs_{team_id}"
        _rec_cache.pop(cache_key, None)
        _rec_cache_time.pop(cache_key, None)
    else:
        _rec_cache = {}
        _rec_cache_time = {}
