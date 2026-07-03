"""
Manager DNA Service
Tracks user FPL decisions and builds behavioral profiles
"""
import os
import psycopg2
from datetime import datetime, timedelta
from typing import Dict, List, Optional
import logging
import json

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

# Import the FPL API client
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
from fpl_api_client import FPLAPIClient

from services.season import get_current_season


# Presentation metadata for each archetype, used by the dashboard DNA card.
# Keys MUST stay in sync with ManagerDNAService.ARCHETYPES — guarded by
# tests/test_manager_dna_display.py so the two can't silently drift again.
ARCHETYPE_DISPLAY = {
    'template_follower': {'icon': 'groups',          'name': 'The Loyalist',          'tagline': 'Trusts the crowd, hates regret',     'color': 'green'},
    'contrarian':        {'icon': 'trending_up',     'name': 'The Maverick',          'tagline': 'Zig when others zag',                'color': 'red'},
    'form_chaser':       {'icon': 'whatshot',        'name': 'The Heat-Seeker',       'tagline': 'Rides the hot hand',                 'color': 'orange'},
    'fixture_trader':    {'icon': 'calendar_month',  'name': 'The Strategist',        'tagline': 'Plays the fixture ticker',           'color': 'blue'},
    'reactive_manager':  {'icon': 'bolt',            'name': 'The Knee-Jerk',         'tagline': 'Reacts to last week',                'color': 'yellow'},
    'aggressive_trader': {'icon': 'swords',          'name': 'The Tinkerman',         'tagline': 'Three transfers and a -8 by Friday', 'color': 'purple'},
    'set_and_forget':    {'icon': 'lock',            'name': 'The Set-and-Forgetter', 'tagline': 'Sets it once, somehow thrives',      'color': 'gray'},
    'balanced':          {'icon': 'balance',         'name': 'The All-Rounder',       'tagline': 'No single tell, no single weakness', 'color': 'teal'},
}


def get_archetype_display(archetype: str) -> dict:
    """Return display metadata for an archetype, falling back to a generic
    treatment for unknown keys (keeps the dashboard card from breaking)."""
    return ARCHETYPE_DISPLAY.get(archetype, {
        'icon': 'fingerprint',
        'name': (archetype or 'Unknown').replace('_', ' ').title(),
        'tagline': '',
        'color': 'gray',
    })


class ManagerDNAService:
    """Tracks and analyzes user FPL decisions to build behavioral profiles"""

    CURRENT_SEASON = get_current_season()

    # Manager archetypes
    ARCHETYPES = {
        'template_follower': 'The Loyalist — owns every must-have and rides the popular captain. Safe, steady, and never the one who misses the haul.',
        'contrarian': 'The Maverick — zigs when the crowd zags, backing differentials and brave captains to climb fast (or fall hard).',
        'form_chaser': 'The Heat-Seeker — buys whoever hauled last week, chasing the hot hand from gameweek to gameweek.',
        'fixture_trader': 'The Strategist — plays the fixture ticker, rotating the squad around the green runs three gameweeks ahead.',
        'reactive_manager': 'The Knee-Jerk — red arrow on Saturday, panic transfer on Sunday. Decisions ruled by last week.',
        'aggressive_trader': 'The Tinkerman — can\'t leave the team alone, taking hit after hit in search of the perfect XI.',
        'set_and_forget': 'The Set-and-Forgetter — picks a squad, disappears, and somehow still finishes near the top.',
        'balanced': 'The All-Rounder — a measured mix of every style, with no single tell and no single weakness.'
    }

    def __init__(self):
        self.database_url = os.getenv("DATABASE_URL")
        if not self.database_url:
            raise ValueError("DATABASE_URL not found in environment")
        self.fpl_client = FPLAPIClient()

    def get_connection(self):
        """Get a database connection"""
        return psycopg2.connect(self.database_url, sslmode='require')

    def execute_query(self, query: str, params: tuple = None) -> List[Dict]:
        """Execute a SELECT query and return results as list of dicts"""
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(query, params or ())
            if cursor.description:
                columns = [desc[0] for desc in cursor.description]
                return [dict(zip(columns, row)) for row in cursor.fetchall()]
            return []
        finally:
            conn.close()

    def execute_write(self, query: str, params: tuple = None) -> Optional[int]:
        """Execute an INSERT/UPDATE query, return last inserted ID if applicable"""
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(query, params or ())
            conn.commit()
            # Try to get the last inserted ID
            try:
                return cursor.fetchone()[0] if cursor.description else None
            except:
                return None
        finally:
            conn.close()

    # =========================================================================
    # USER MANAGEMENT
    # =========================================================================

    def create_or_get_user(
        self,
        email: str,
        fpl_team_id: int = None,
        referral_source: Optional[str] = None,
        referral_source_other: Optional[str] = None,
    ) -> int:
        """
        Create a new user or get existing user ID. Returns user_id.

        referral_source / _other are captured ONLY on user creation so the
        original attribution is preserved across reconnects. Stored in
        users.settings JSONB as settings.referral.{source, other, captured_at}.
        """
        check_query = "SELECT id FROM users WHERE email = %s"
        existing = self.execute_query(check_query, (email,))

        if existing:
            user_id = existing[0]['id']
            if fpl_team_id:
                update_query = """
                    UPDATE users SET fpl_team_id = %s, last_login = NOW()
                    WHERE id = %s
                """
                self.execute_write(update_query, (fpl_team_id, user_id))
            return user_id

        # New user — bake referral attribution into settings on insert
        import json as _json
        from datetime import datetime as _datetime
        settings: Dict = {}
        if referral_source:
            settings['referral'] = {
                'source': referral_source,
                'other': referral_source_other or None,
                'captured_at': _datetime.utcnow().isoformat() + 'Z',
            }

        insert_query = """
            INSERT INTO users (email, fpl_team_id, settings, created_at, last_login)
            VALUES (%s, %s, %s::jsonb, NOW(), NOW())
            RETURNING id
        """
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(insert_query, (email, fpl_team_id, _json.dumps(settings)))
            user_id = cursor.fetchone()[0]
            conn.commit()
            logger.info(
                f"Created new user {user_id} for email {email} "
                f"referral={referral_source or 'none'}"
            )
            return user_id
        finally:
            conn.close()

    def get_user_by_email(self, email: str) -> Optional[Dict]:
        """Get user by email"""
        query = "SELECT * FROM users WHERE email = %s"
        results = self.execute_query(query, (email,))
        return results[0] if results else None

    def get_user_by_team_id(self, fpl_team_id: int) -> Optional[Dict]:
        """Get user by FPL team ID"""
        query = "SELECT * FROM users WHERE fpl_team_id = %s"
        results = self.execute_query(query, (fpl_team_id,))
        return results[0] if results else None

    # =========================================================================
    # WATCHLIST PERSISTENCE
    # =========================================================================

    def get_watchlist(self, user_id: int) -> list:
        """Read the stored watchlist from users.settings JSONB.

        Returns the list exactly as stored — either durable records
        ``[{'code': int, 'name': str}, ...]`` (current format, survives FPL's
        per-season element-id recycling) or legacy element ids ``[int, ...]``.
        Callers resolve these to current-season ids via the live bootstrap;
        see services.watchlist.records_to_session_ids.
        """
        query = "SELECT settings->'watchlist' AS watchlist FROM users WHERE id = %s"
        results = self.execute_query(query, (user_id,))
        if results and results[0].get('watchlist'):
            wl = results[0]['watchlist']
            if isinstance(wl, str):
                wl = json.loads(wl)
            return wl if isinstance(wl, list) else []
        return []

    def save_watchlist(self, user_id: int, watchlist: list) -> None:
        """Write watchlist to users.settings JSONB column via jsonb_set"""
        query = """
            UPDATE users
            SET settings = jsonb_set(
                COALESCE(settings, '{}'),
                '{watchlist}',
                %s::jsonb
            )
            WHERE id = %s
        """
        self.execute_write(query, (json.dumps(watchlist), user_id))

    # =========================================================================
    # DECISION TRACKING
    # =========================================================================

    def record_gameweek_snapshot(
        self,
        user_id: int,
        fpl_team_id: int,
        gameweek: int,
        ownership_data: Dict = None
    ) -> bool:
        """
        Capture user's decisions for a gameweek.
        Should be called after deadline or when reviewing past decisions.
        """
        logger.info(f"Recording GW{gameweek} snapshot for user {user_id}")

        try:
            # Fetch team data from FPL API
            picks_data = self.fpl_client.get_team_picks(fpl_team_id, gameweek)
            transfers_data = self.fpl_client.get_team_transfers(fpl_team_id)
            history_data = self.fpl_client.get_team_history(fpl_team_id)

            if not picks_data:
                logger.warning(f"No picks data for team {fpl_team_id} GW{gameweek}")
                return False

            # Get bootstrap for player names
            bootstrap = self.fpl_client.get_bootstrap_static()
            players_map = {p['id']: p for p in bootstrap.get('elements', [])}

            # Extract captain info
            picks = picks_data.get('picks', [])
            captain_pick = next((p for p in picks if p.get('is_captain')), None)
            captain_id = captain_pick.get('element') if captain_pick else None
            captain_player = players_map.get(captain_id, {})
            captain_name = captain_player.get('web_name', 'Unknown')
            captain_ownership = float(captain_player.get('selected_by_percent', 0))

            # Determine if captain was a popular choice (top 3 by ownership among their picks)
            pick_ownerships = [
                (p.get('element'), float(players_map.get(p.get('element'), {}).get('selected_by_percent', 0)))
                for p in picks
            ]
            pick_ownerships.sort(key=lambda x: x[1], reverse=True)
            top_3_ids = [p[0] for p in pick_ownerships[:3]]
            captain_was_popular = captain_id in top_3_ids

            # Extract transfer info for this gameweek
            gw_transfers = [t for t in (transfers_data or []) if t.get('event') == gameweek]
            transfers_count = len(gw_transfers)

            # Transfer timing (hours before deadline would require deadline data)
            # For now, we'll estimate based on transfer order in the week
            transfer_day = None
            transfer_hours_before = None
            if gw_transfers:
                # Get first transfer time
                first_transfer = min(gw_transfers, key=lambda x: x.get('time', ''))
                transfer_time = first_transfer.get('time')
                if transfer_time:
                    # Parse ISO format time
                    try:
                        dt = datetime.fromisoformat(transfer_time.replace('Z', '+00:00'))
                        transfer_day = dt.weekday()
                    except:
                        pass

            # Calculate points hit
            entry_history = picks_data.get('entry_history', {})
            points_hit = entry_history.get('event_transfers_cost', 0)

            # Build transfers in/out details
            transfers_in = []
            transfers_out = []
            chased_form = False
            targeted_fixtures = False

            for t in gw_transfers:
                player_in = players_map.get(t.get('element_in'), {})
                player_out = players_map.get(t.get('element_out'), {})

                transfers_in.append({
                    'player_id': t.get('element_in'),
                    'name': player_in.get('web_name', 'Unknown'),
                    'ownership': float(player_in.get('selected_by_percent', 0)),
                    'form': float(player_in.get('form', 0))
                })

                transfers_out.append({
                    'player_id': t.get('element_out'),
                    'name': player_out.get('web_name', 'Unknown'),
                    'ownership': float(player_out.get('selected_by_percent', 0))
                })

                # Check if chasing form (player_in form > 5)
                if float(player_in.get('form', 0)) > 5:
                    chased_form = True

            # Check chip usage
            active_chip = picks_data.get('active_chip')

            # Calculate team template score (how many template players in squad)
            # Template = players with >15% ownership
            template_count = sum(
                1 for p in picks
                if float(players_map.get(p.get('element'), {}).get('selected_by_percent', 0)) > 15
            )
            team_template_score = template_count / 15  # Normalize to 0-1

            # Count differentials (< 5% ownership)
            differentials_count = sum(
                1 for p in picks
                if float(players_map.get(p.get('element'), {}).get('selected_by_percent', 0)) < 5
            )

            # Get outcomes from history
            gw_history = None
            if history_data and 'current' in history_data:
                gw_history = next(
                    (h for h in history_data['current'] if h.get('event') == gameweek),
                    None
                )

            gw_rank = gw_history.get('rank') if gw_history else None
            gw_points = gw_history.get('points') if gw_history else entry_history.get('points')
            overall_rank = gw_history.get('overall_rank') if gw_history else entry_history.get('overall_rank')

            # Calculate rank change (need previous gameweek data)
            rank_change = None
            if history_data and 'current' in history_data and gameweek > 1:
                prev_gw = next(
                    (h for h in history_data['current'] if h.get('event') == gameweek - 1),
                    None
                )
                if prev_gw and gw_history:
                    prev_rank = prev_gw.get('overall_rank', 0)
                    curr_rank = gw_history.get('overall_rank', 0)
                    if prev_rank and curr_rank:
                        rank_change = prev_rank - curr_rank  # Positive = green arrow

            # Insert/update decision record
            query = """
                INSERT INTO manager_decisions (
                    user_id, season, gameweek,
                    captain_player_id, captain_name, captain_ownership, captain_was_popular,
                    transfer_day_of_week, transfer_hours_before_deadline,
                    transfers_count, points_hit,
                    transfers_in, transfers_out, chased_form, targeted_fixtures,
                    chip_used, team_template_score, differentials_count,
                    gw_rank, gw_points, overall_rank, rank_change
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                )
                ON CONFLICT (user_id, season, gameweek)
                DO UPDATE SET
                    captain_player_id = EXCLUDED.captain_player_id,
                    captain_name = EXCLUDED.captain_name,
                    captain_ownership = EXCLUDED.captain_ownership,
                    captain_was_popular = EXCLUDED.captain_was_popular,
                    transfers_count = EXCLUDED.transfers_count,
                    points_hit = EXCLUDED.points_hit,
                    transfers_in = EXCLUDED.transfers_in,
                    transfers_out = EXCLUDED.transfers_out,
                    chased_form = EXCLUDED.chased_form,
                    chip_used = EXCLUDED.chip_used,
                    team_template_score = EXCLUDED.team_template_score,
                    differentials_count = EXCLUDED.differentials_count,
                    gw_rank = EXCLUDED.gw_rank,
                    gw_points = EXCLUDED.gw_points,
                    overall_rank = EXCLUDED.overall_rank,
                    rank_change = EXCLUDED.rank_change,
                    recorded_at = NOW()
            """

            self.execute_write(query, (
                user_id, self.CURRENT_SEASON, gameweek,
                captain_id, captain_name, captain_ownership, captain_was_popular,
                transfer_day, transfer_hours_before,
                transfers_count, points_hit,
                json.dumps(transfers_in), json.dumps(transfers_out),
                chased_form, targeted_fixtures,
                active_chip, team_template_score, differentials_count,
                gw_rank, gw_points, overall_rank, rank_change
            ))

            logger.info(f"Recorded GW{gameweek} snapshot for user {user_id}")
            return True

        except Exception as e:
            logger.error(f"Error recording snapshot: {e}")
            return False

    # =========================================================================
    # PROFILE CALCULATION
    # =========================================================================

    def update_profile(self, user_id: int) -> Dict:
        """
        Recalculate manager profile based on all recorded decisions.
        """
        logger.info(f"Updating profile for user {user_id}")

        # Get all decisions for this season
        decisions_query = """
            SELECT * FROM manager_decisions
            WHERE user_id = %s AND season = %s
            ORDER BY gameweek
        """
        decisions = self.execute_query(decisions_query, (user_id, self.CURRENT_SEASON))

        if not decisions:
            logger.warning(f"No decisions found for user {user_id}")
            return {}

        total_gws = len(decisions)

        # Captain tendencies
        popular_captain_count = sum(1 for d in decisions if d.get('captain_was_popular'))
        captain_template_rate = popular_captain_count / total_gws if total_gws > 0 else 0
        captain_avg_ownership = sum(float(d.get('captain_ownership') or 0) for d in decisions) / total_gws if total_gws > 0 else 0

        # Transfer tendencies
        transfer_gws = [d for d in decisions if d.get('transfers_count', 0) > 0]
        early_transfer_count = sum(1 for d in transfer_gws if (d.get('transfer_day_of_week') or 7) < 4)  # Mon-Wed
        early_transfer_rate = early_transfer_count / len(transfer_gws) if transfer_gws else 0

        form_chase_count = sum(1 for d in decisions if d.get('chased_form'))
        form_chaser_rate = form_chase_count / len(transfer_gws) if transfer_gws else 0

        fixture_target_count = sum(1 for d in decisions if d.get('targeted_fixtures'))
        fixture_targeter_rate = fixture_target_count / len(transfer_gws) if transfer_gws else 0

        hit_gws = sum(1 for d in decisions if (d.get('points_hit') or 0) > 0)
        hit_taker_rate = hit_gws / total_gws if total_gws > 0 else 0

        total_hits = sum(d.get('points_hit') or 0 for d in decisions)
        avg_hits_per_season = total_hits / 4 if total_gws > 0 else 0  # Normalize to points

        # Risk profile
        avg_template_score = sum(float(d.get('team_template_score') or 0) for d in decisions) / total_gws if total_gws > 0 else 0
        template_deviation = 1 - avg_template_score

        avg_differentials = sum(d.get('differentials_count') or 0 for d in decisions) / total_gws if total_gws > 0 else 0
        differentials_affinity = min(avg_differentials / 5, 1.0)  # Normalize to 0-1

        # Reaction patterns
        panic_transfers = 0
        green_holds = 0
        for i, d in enumerate(decisions[1:], 1):
            prev = decisions[i-1]
            prev_rank_change = prev.get('rank_change')
            curr_transfers = d.get('transfers_count', 0)

            if prev_rank_change is not None:
                if prev_rank_change < 0 and curr_transfers > 1:  # Red arrow followed by multiple transfers
                    panic_transfers += 1
                elif prev_rank_change > 0 and curr_transfers == 0:  # Green arrow followed by hold
                    green_holds += 1

        panic_rate = panic_transfers / (total_gws - 1) if total_gws > 1 else 0
        green_hold_rate = green_holds / (total_gws - 1) if total_gws > 1 else 0

        # Classify archetype
        archetype = self._classify_archetype(
            captain_template_rate,
            differentials_affinity,
            form_chaser_rate,
            fixture_targeter_rate,
            panic_rate,
            hit_taker_rate
        )

        # Confidence score based on sample size
        confidence = min(total_gws / 10, 1.0)  # Full confidence after 10 GWs

        # Store profile
        query = """
            INSERT INTO manager_profiles (
                user_id, season,
                captain_template_rate, captain_avg_ownership,
                early_transfer_rate, form_chaser_rate, fixture_targeter_rate,
                hit_taker_rate, avg_hits_per_season,
                differentials_affinity, template_deviation,
                panic_transfer_rate, green_arrow_hold_rate,
                manager_archetype, confidence_score
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
            )
            ON CONFLICT (user_id, season)
            DO UPDATE SET
                captain_template_rate = EXCLUDED.captain_template_rate,
                captain_avg_ownership = EXCLUDED.captain_avg_ownership,
                early_transfer_rate = EXCLUDED.early_transfer_rate,
                form_chaser_rate = EXCLUDED.form_chaser_rate,
                fixture_targeter_rate = EXCLUDED.fixture_targeter_rate,
                hit_taker_rate = EXCLUDED.hit_taker_rate,
                avg_hits_per_season = EXCLUDED.avg_hits_per_season,
                differentials_affinity = EXCLUDED.differentials_affinity,
                template_deviation = EXCLUDED.template_deviation,
                panic_transfer_rate = EXCLUDED.panic_transfer_rate,
                green_arrow_hold_rate = EXCLUDED.green_arrow_hold_rate,
                manager_archetype = EXCLUDED.manager_archetype,
                confidence_score = EXCLUDED.confidence_score,
                updated_at = NOW()
        """

        self.execute_write(query, (
            user_id, self.CURRENT_SEASON,
            captain_template_rate, captain_avg_ownership,
            early_transfer_rate, form_chaser_rate, fixture_targeter_rate,
            hit_taker_rate, avg_hits_per_season,
            differentials_affinity, template_deviation,
            panic_rate, green_hold_rate,
            archetype, confidence
        ))

        profile = {
            'user_id': user_id,
            'season': self.CURRENT_SEASON,
            'captain_template_rate': captain_template_rate,
            'captain_avg_ownership': captain_avg_ownership,
            'early_transfer_rate': early_transfer_rate,
            'form_chaser_rate': form_chaser_rate,
            'fixture_targeter_rate': fixture_targeter_rate,
            'hit_taker_rate': hit_taker_rate,
            'differentials_affinity': differentials_affinity,
            'template_deviation': template_deviation,
            'panic_transfer_rate': panic_rate,
            'green_arrow_hold_rate': green_hold_rate,
            'manager_archetype': archetype,
            'confidence_score': confidence,
            'total_gameweeks': total_gws
        }

        logger.info(f"Updated profile for user {user_id}: {archetype}")

        # Augment with patience score
        try:
            patience = self.compute_patience_score(user_id, self.CURRENT_SEASON)
            if patience.get('avg_hold_duration') is not None:
                self.execute_write("""
                    UPDATE manager_profiles
                    SET avg_hold_duration = %s,
                        patience_class = %s,
                        quick_sells_pct = %s
                    WHERE user_id = %s AND season = %s
                """, (
                    patience['avg_hold_duration'],
                    patience['patience_class'],
                    patience['quick_sells_pct'],
                    user_id, self.CURRENT_SEASON
                ))
        except Exception as e:
            logger.warning(f"Patience update error: {e}")

        # Augment with decision quality average
        try:
            dq_rows = self.execute_query("""
                SELECT AVG(decision_score)::NUMERIC(5,2) AS dqa
                FROM transfer_decision_quality
                WHERE user_id = %s AND season = %s
            """, (user_id, self.CURRENT_SEASON))
            if dq_rows and dq_rows[0].get('dqa') is not None:
                self.execute_write("""
                    UPDATE manager_profiles
                    SET decision_quality_avg = %s
                    WHERE user_id = %s AND season = %s
                """, (float(dq_rows[0]['dqa']), user_id, self.CURRENT_SEASON))
        except Exception as e:
            logger.warning(f"DQA update error: {e}")

        return profile

    def _classify_archetype(
        self,
        captain_template_rate: float,
        differentials_affinity: float,
        form_chaser_rate: float,
        fixture_targeter_rate: float,
        panic_rate: float,
        hit_taker_rate: float
    ) -> str:
        """Classify manager into an archetype based on behavioral metrics"""

        # High template following + low differentials = template_follower
        if captain_template_rate > 0.7 and differentials_affinity < 0.2:
            return 'template_follower'

        # Low template + high differentials = contrarian
        if captain_template_rate < 0.3 and differentials_affinity > 0.4:
            return 'contrarian'

        # High form chasing = form_chaser
        if form_chaser_rate > 0.6:
            return 'form_chaser'

        # High fixture targeting = fixture_trader
        if fixture_targeter_rate > 0.6:
            return 'fixture_trader'

        # High panic rate = reactive_manager
        if panic_rate > 0.4:
            return 'reactive_manager'

        # High hit rate = aggressive_trader
        if hit_taker_rate > 0.4:
            return 'aggressive_trader'

        # Default
        return 'balanced'

    # =========================================================================
    # QUERY METHODS
    # =========================================================================

    def get_profile(self, user_id: int) -> Optional[Dict]:
        """Get manager profile for a user"""
        query = """
            SELECT * FROM manager_profiles
            WHERE user_id = %s AND season = %s
        """
        results = self.execute_query(query, (user_id, self.CURRENT_SEASON))
        return results[0] if results else None

    def get_recent_decisions(self, user_id: int, limit: int = 5) -> List[Dict]:
        """Get user's recent gameweek decisions"""
        query = """
            SELECT * FROM manager_decisions
            WHERE user_id = %s AND season = %s
            ORDER BY gameweek DESC
            LIMIT %s
        """
        decisions = self.execute_query(query, (user_id, self.CURRENT_SEASON, limit))

        # Parse JSON fields
        for d in decisions:
            for field in ['transfers_in', 'transfers_out']:
                if d.get(field) and isinstance(d[field], str):
                    d[field] = json.loads(d[field])

        return decisions

    def get_decision_streak(self, user_id: int) -> Dict:
        """Calculate current streak of green/red arrows"""
        decisions = self.get_recent_decisions(user_id, limit=10)

        streak_type = None
        streak_count = 0

        for d in decisions:
            rank_change = d.get('rank_change')
            if rank_change is None:
                break

            current_type = 'green' if rank_change > 0 else 'red'

            if streak_type is None:
                streak_type = current_type
                streak_count = 1
            elif current_type == streak_type:
                streak_count += 1
            else:
                break

        return {
            'type': streak_type,
            'count': streak_count
        }

    # =========================================================================
    # CONTEXT BUILDING FOR AI
    # =========================================================================

    # =========================================================================
    # TRANSFER DNA ANALYSIS
    # =========================================================================

    def analyze_transfer_outcomes(self, fpl_team_id: int) -> Dict:
        """
        Analyze all transfers and their outcomes.
        Returns detailed transfer DNA analysis including success rates, hit ROI, and warnings.
        """
        try:
            # Get all transfers for this team
            transfers = self.fpl_client.get_team_transfers(fpl_team_id)
            if not transfers:
                return self._empty_transfer_dna()

            # Get finished gameweeks
            finished_gws = self.fpl_client.get_finished_gameweeks()
            if not finished_gws:
                return self._empty_transfer_dna()

            # Get bootstrap for player info and deadline times
            bootstrap = self.fpl_client.get_bootstrap_static()
            players_map = {p['id']: p for p in bootstrap.get('elements', [])}
            events_map = {e['id']: e for e in bootstrap.get('events', [])}

            # Calculate outcomes for each transfer in finished gameweeks
            outcomes = []
            for transfer in transfers:
                gw = transfer.get('event')
                if gw not in finished_gws:
                    continue

                # Get live data for that gameweek
                live_data = self.fpl_client.get_live_gameweek(gw)
                if not live_data:
                    continue

                elements = live_data.get('elements', [])
                # Convert to dict for easier lookup
                live_map = {e['id']: e for e in elements}

                player_in_id = transfer.get('element_in')
                player_out_id = transfer.get('element_out')

                player_in_live = live_map.get(player_in_id, {})
                player_out_live = live_map.get(player_out_id, {})

                player_in_points = player_in_live.get('stats', {}).get('total_points', 0)
                player_out_points = player_out_live.get('stats', {}).get('total_points', 0)

                # Get player info at time of transfer
                player_in_info = players_map.get(player_in_id, {})

                # Calculate transfer timing (hours before deadline)
                hours_before = self._calculate_hours_before_deadline(
                    transfer.get('time'),
                    events_map.get(gw, {}).get('deadline_time')
                )

                # Check if this was a form chase (form > 5 at time of transfer)
                # Note: We use current form as proxy since historical form isn't available
                was_form_chase = float(player_in_info.get('form', 0)) > 5.0

                outcomes.append({
                    'gameweek': gw,
                    'player_in_id': player_in_id,
                    'player_in_name': player_in_info.get('web_name', 'Unknown'),
                    'player_out_id': player_out_id,
                    'player_out_name': players_map.get(player_out_id, {}).get('web_name', 'Unknown'),
                    'player_in_points': player_in_points,
                    'player_out_points': player_out_points,
                    'points_delta': player_in_points - player_out_points,
                    'hours_before_deadline': hours_before,
                    'was_form_chase': was_form_chase,
                    'player_in_form': float(player_in_info.get('form', 0))
                })

            if not outcomes:
                return self._empty_transfer_dna()

            # Calculate metrics
            total_transfers = len(outcomes)

            # Transfer success rate (player_in outscored player_out)
            successful_transfers = sum(1 for o in outcomes if o['points_delta'] > 0)
            success_rate = (successful_transfers / total_transfers * 100) if total_transfers > 0 else 0

            # Hit ROI calculation
            # Get history to determine which GWs had hits
            history = self.fpl_client.get_team_history(fpl_team_id)
            hit_gws = set()
            if history and 'current' in history:
                for gw_data in history['current']:
                    if gw_data.get('event_transfers_cost', 0) > 0:
                        hit_gws.add(gw_data['event'])

            hit_outcomes = [o for o in outcomes if o['gameweek'] in hit_gws]
            hit_roi_data = self._calculate_hit_roi(hit_outcomes)

            # Form chase success rate
            form_chase_data = self._calculate_form_chase_success(outcomes)

            # Timing analysis
            timing_data = self._analyze_transfer_timing(outcomes)

            # Generate warnings
            warnings = self._get_transfer_warnings({
                'total_transfers': total_transfers,
                'success_rate': success_rate,
                'hit_rate': len(hit_gws) / len(finished_gws) if finished_gws else 0,
                'hit_roi': hit_roi_data['roi'],
                'total_hits': hit_roi_data['hits_taken'],
                'form_chase_success': form_chase_data['success_rate'],
                'deadline_day_rate': timing_data['deadline_day_rate']
            })

            return {
                'total_transfers': total_transfers,
                'success_rate': round(success_rate, 1),
                'successful_transfers': successful_transfers,
                'hit_roi': hit_roi_data['roi'],
                'hits_taken': hit_roi_data['hits_taken'],
                'hit_roi_avg': hit_roi_data['avg_roi_per_hit'],
                'form_success': round(form_chase_data['success_rate'] * 100, 1),
                'form_chases': form_chase_data['total_form_chases'],
                'timing_style': timing_data['style'],
                'early_rate': round(timing_data['early_rate'] * 100, 1),
                'deadline_day_rate': round(timing_data['deadline_day_rate'] * 100, 1),
                'warnings': warnings,
                'recent_transfers': outcomes[-5:]  # Last 5 transfers for detail view
            }

        except Exception as e:
            logger.error(f"Error analyzing transfer outcomes: {e}")
            return self._empty_transfer_dna()

    def _empty_transfer_dna(self) -> Dict:
        """Return empty transfer DNA structure"""
        return {
            'total_transfers': 0,
            'success_rate': 0,
            'successful_transfers': 0,
            'hit_roi': 0,
            'hits_taken': 0,
            'hit_roi_avg': 0,
            'form_success': 0,
            'form_chases': 0,
            'timing_style': 'Unknown',
            'early_rate': 0,
            'deadline_day_rate': 0,
            'warnings': [],
            'recent_transfers': []
        }

    def _calculate_hours_before_deadline(self, transfer_time: str, deadline_time: str) -> Optional[int]:
        """Calculate hours between transfer and deadline"""
        if not transfer_time or not deadline_time:
            return None
        try:
            from datetime import datetime
            transfer_dt = datetime.fromisoformat(transfer_time.replace('Z', '+00:00'))
            deadline_dt = datetime.fromisoformat(deadline_time.replace('Z', '+00:00'))
            delta = deadline_dt - transfer_dt
            return max(0, int(delta.total_seconds() / 3600))
        except Exception:
            return None

    def _calculate_hit_roi(self, hit_outcomes: List[Dict]) -> Dict:
        """Calculate ROI for transfers that cost points"""
        if not hit_outcomes:
            return {
                'hits_taken': 0,
                'total_cost': 0,
                'points_gained': 0,
                'roi': 0,
                'avg_roi_per_hit': 0
            }

        total_hit_cost = len(hit_outcomes) * 4
        points_gained = sum(o['points_delta'] for o in hit_outcomes)
        roi = points_gained - total_hit_cost

        return {
            'hits_taken': len(hit_outcomes),
            'total_cost': total_hit_cost,
            'points_gained': points_gained,
            'roi': roi,
            'avg_roi_per_hit': round(roi / len(hit_outcomes), 1) if hit_outcomes else 0
        }

    def _calculate_form_chase_success(self, outcomes: List[Dict]) -> Dict:
        """Calculate success rate of form-chasing transfers"""
        form_chases = [o for o in outcomes if o.get('was_form_chase')]

        if not form_chases:
            return {
                'total_form_chases': 0,
                'successful': 0,
                'success_rate': 0
            }

        # A form chase is successful if player scored >= their form average
        successful = sum(1 for fc in form_chases if fc['player_in_points'] >= fc['player_in_form'])

        return {
            'total_form_chases': len(form_chases),
            'successful': successful,
            'success_rate': successful / len(form_chases) if form_chases else 0
        }

    def _analyze_transfer_timing(self, outcomes: List[Dict]) -> Dict:
        """Analyze transfer timing patterns"""
        timed_transfers = [o for o in outcomes if o.get('hours_before_deadline') is not None]

        if not timed_transfers:
            return {
                'style': 'Unknown',
                'early_rate': 0,
                'deadline_day_rate': 0
            }

        # Early = >72 hours before deadline (3+ days)
        # Deadline day = <24 hours
        early_count = sum(1 for o in timed_transfers if o['hours_before_deadline'] > 72)
        deadline_count = sum(1 for o in timed_transfers if o['hours_before_deadline'] < 24)

        early_rate = early_count / len(timed_transfers)
        deadline_rate = deadline_count / len(timed_transfers)

        if early_rate > 0.5:
            style = 'Early Bird'
        elif deadline_rate > 0.5:
            style = 'Deadline Day'
        else:
            style = 'Mid-Week'

        return {
            'style': style,
            'early_rate': early_rate,
            'deadline_day_rate': deadline_rate
        }

    def _get_transfer_warnings(self, analysis: Dict) -> List[Dict]:
        """Generate personalized warnings based on transfer patterns"""
        warnings = []

        # Hit frequency warning
        if analysis.get('hit_rate', 0) > 0.3:
            severity = 'high' if analysis.get('hit_roi', 0) < 0 else 'medium'
            roi = analysis.get('hit_roi', 0)
            hits = analysis.get('total_hits', 0)
            warnings.append({
                'type': 'hit_frequency',
                'severity': severity,
                'message': f"You take hits often ({hits} this season). Hit ROI: {roi:+.0f} pts"
            })

        # Form chasing warning (if success rate < 40%)
        if analysis.get('form_chase_success', 1) < 0.4 and analysis.get('total_transfers', 0) >= 5:
            rate = analysis.get('form_chase_success', 0)
            warnings.append({
                'type': 'form_chasing',
                'severity': 'high',
                'message': f"Form-chasing transfers succeed only {rate*100:.0f}% of the time for you"
            })

        # Low overall success rate warning
        if analysis.get('success_rate', 100) < 40 and analysis.get('total_transfers', 0) >= 5:
            rate = analysis.get('success_rate', 0)
            warnings.append({
                'type': 'low_success',
                'severity': 'high',
                'message': f"Only {rate:.0f}% of your transfers have been successful this season"
            })

        # Deadline day warning
        if analysis.get('deadline_day_rate', 0) > 0.6:
            warnings.append({
                'type': 'deadline_timing',
                'severity': 'medium',
                'message': "You often wait until deadline day - consider earlier transfers for price rises"
            })

        return warnings

    # =========================================================================
    # TRANSFER TIMING INTELLIGENCE
    # =========================================================================

    def analyze_transfer_timing_intelligence(self, fpl_team_id: int) -> Dict:
        """
        Analyze transfer timing patterns and their correlation with success.

        Returns:
        - profile: Timing profile (Early Bird, Deadline Specialist, Balanced Timer)
        - timing_breakdown: Transfers grouped by timing bracket
        - price_capture: How often user caught rising players early
        - insights: Personalized timing insights
        """
        try:
            # Get all transfers for this team
            transfers = self.fpl_client.get_team_transfers(fpl_team_id)
            if not transfers:
                return self._empty_timing_intelligence()

            # Get bootstrap for player info and deadline times
            bootstrap = self.fpl_client.get_bootstrap_static()
            players_map = {p['id']: p for p in bootstrap.get('elements', [])}
            events_map = {e['id']: e for e in bootstrap.get('events', [])}

            # Timing brackets
            early_transfers = []    # >72 hours before deadline
            mid_transfers = []      # 24-72 hours
            deadline_transfers = []  # <24 hours

            # Price capture tracking
            risers_caught = 0
            risers_missed = 0

            for t in transfers:
                gw = t.get('event')
                transfer_time = t.get('time')
                player_in_id = t.get('element_in')

                if not gw or not transfer_time:
                    continue

                # Calculate hours before deadline
                deadline = events_map.get(gw, {}).get('deadline_time')
                hours_before = self._calculate_hours_before_deadline(transfer_time, deadline)

                if hours_before is None:
                    continue

                # Get player's transfer velocity
                player_in = players_map.get(player_in_id, {})
                transfers_in = player_in.get('transfers_in_event', 0)
                transfers_out = player_in.get('transfers_out_event', 0)
                net_transfers = transfers_in - transfers_out

                transfer_data = {
                    'gameweek': gw,
                    'hours_before': hours_before,
                    'player_in': player_in.get('web_name', 'Unknown'),
                    'net_transfers': net_transfers,
                    'is_riser': net_transfers > 50000
                }

                # Categorize by timing
                if hours_before > 72:
                    early_transfers.append(transfer_data)
                elif hours_before > 24:
                    mid_transfers.append(transfer_data)
                else:
                    deadline_transfers.append(transfer_data)

                # Track price capture
                # Early transfer catching a rising player = good timing
                if hours_before > 48 and net_transfers > 50000:
                    risers_caught += 1
                # Deadline transfer on a heavily trending player = missed opportunity
                elif hours_before < 24 and net_transfers > 100000:
                    risers_missed += 1

            total = len(early_transfers) + len(mid_transfers) + len(deadline_transfers)

            if total == 0:
                return self._empty_timing_intelligence()

            # Calculate percentages
            early_pct = len(early_transfers) / total * 100
            mid_pct = len(mid_transfers) / total * 100
            deadline_pct = len(deadline_transfers) / total * 100

            # Determine timing profile
            if early_pct > 50:
                profile = {
                    'name': 'Early Bird',
                    'icon': '🐦',
                    'description': f'You make {early_pct:.0f}% of transfers 3+ days before deadline'
                }
            elif deadline_pct > 50:
                profile = {
                    'name': 'Deadline Specialist',
                    'icon': '⏰',
                    'description': f'You make {deadline_pct:.0f}% of transfers on deadline day'
                }
            else:
                profile = {
                    'name': 'Balanced Timer',
                    'icon': '⚖️',
                    'description': 'You spread transfers throughout the week'
                }

            # Calculate price capture rate
            total_price_events = risers_caught + risers_missed
            capture_rate = (risers_caught / total_price_events * 100) if total_price_events > 0 else 0

            # Generate insights
            insights = self._generate_timing_insights(
                early_transfers, mid_transfers, deadline_transfers,
                risers_caught, risers_missed
            )

            return {
                'profile': profile,
                'timing_breakdown': {
                    'early': {'count': len(early_transfers), 'label': 'Early (>72h)'},
                    'mid': {'count': len(mid_transfers), 'label': 'Mid (24-72h)'},
                    'deadline': {'count': len(deadline_transfers), 'label': 'Deadline (<24h)'}
                },
                'total_transfers': total,
                'price_capture': {
                    'risers_caught': risers_caught,
                    'risers_missed': risers_missed,
                    'capture_rate': round(capture_rate, 0)
                },
                'insights': insights
            }

        except Exception as e:
            logger.error(f"Error analyzing transfer timing intelligence: {e}")
            return self._empty_timing_intelligence()

    def _generate_timing_insights(
        self,
        early: List[Dict],
        mid: List[Dict],
        deadline: List[Dict],
        caught: int,
        missed: int
    ) -> List[str]:
        """Generate personalized timing insights"""
        insights = []

        total = len(early) + len(mid) + len(deadline)
        if total == 0:
            return ['No transfers to analyze yet']

        early_pct = len(early) / total * 100
        deadline_pct = len(deadline) / total * 100

        if early_pct > 60:
            insights.append('You transfer early - good for catching price rises, but watch for injury news')
        elif deadline_pct > 60:
            insights.append('You wait until deadline - safer for injuries, but may miss price rises')

        if caught > 0 and caught >= missed:
            insights.append(f'Good timing! You caught {caught} rising players before the rush')
        elif missed > caught and missed > 0:
            insights.append(f'Consider transferring earlier - you missed {missed} price rises')

        # Add a balanced message if neither extreme
        if not insights:
            insights.append('Keep building your transfer history for more detailed insights')

        return insights

    def _empty_timing_intelligence(self) -> Dict:
        """Return empty timing intelligence structure"""
        return {
            'profile': {
                'name': 'New Manager',
                'icon': '🆕',
                'description': 'Make some transfers to see your timing profile'
            },
            'timing_breakdown': {
                'early': {'count': 0, 'label': 'Early (>72h)'},
                'mid': {'count': 0, 'label': 'Mid (24-72h)'},
                'deadline': {'count': 0, 'label': 'Deadline (<24h)'}
            },
            'total_transfers': 0,
            'price_capture': {
                'risers_caught': 0,
                'risers_missed': 0,
                'capture_rate': 0
            },
            'insights': ['No transfers to analyze yet']
        }

    def get_dna_context_for_ai(self, user_id: int) -> str:
        """
        Build a formatted context string for the AI Scout prompt.
        """
        profile = self.get_profile(user_id)

        if not profile:
            return "--- MANAGER DNA ---\nNo behavioral profile available yet. We need more gameweeks of data.\n---"

        archetype = profile.get('manager_archetype', 'unknown')
        archetype_name = get_archetype_display(archetype)['name']
        archetype_desc = self.ARCHETYPES.get(archetype, 'Unknown play style')

        # Get streak info
        streak = self.get_decision_streak(user_id)
        streak_str = f"{streak['count']} {streak['type']} arrows" if streak['type'] else "No streak data"

        # Format risk profile
        diff_affinity = float(profile.get('differentials_affinity', 0))
        if diff_affinity > 0.5:
            risk_level = "High (loves differentials)"
        elif diff_affinity > 0.25:
            risk_level = "Medium"
        else:
            risk_level = "Low (prefers template)"

        # Format captain style
        cap_template = float(profile.get('captain_template_rate', 0))
        if cap_template > 0.7:
            captain_style = "Template follower (usually picks popular captains)"
        elif cap_template > 0.4:
            captain_style = "Mixed (sometimes contrarian)"
        else:
            captain_style = "Contrarian (often picks differential captains)"

        # Format transfer timing
        early_rate = float(profile.get('early_transfer_rate', 0))
        if early_rate > 0.6:
            timing_style = "Early mover (transfers Mon-Wed)"
        elif early_rate > 0.3:
            timing_style = "Mid-week transfers"
        else:
            timing_style = "Deadline day trader"

        context = f"""--- MANAGER DNA (Behavioral Profile) ---
Archetype: {archetype_name}
Description: {archetype_desc}
Confidence: {float(profile.get('confidence_score', 0))*100:.0f}% (based on {int(profile.get('confidence_score', 0)*10)} gameweeks)

Current Streak: {streak_str}

Captain Style: {captain_style}
  - Template rate: {cap_template*100:.0f}% of captains are popular picks
  - Avg captain ownership: {float(profile.get('captain_avg_ownership', 0)):.1f}%

Transfer Behavior:
  - Timing: {timing_style}
  - Form chasing: {float(profile.get('form_chaser_rate', 0))*100:.0f}% of transfers chase recent form
  - Fixture trading: {float(profile.get('fixture_targeter_rate', 0))*100:.0f}% target easy fixtures
  - Hit taking: {float(profile.get('hit_taker_rate', 0))*100:.0f}% of gameweeks involve hits

Risk Profile: {risk_level}
  - Differentials affinity: {diff_affinity*100:.0f}%
  - Template deviation: {float(profile.get('template_deviation', 0))*100:.0f}%

Reaction Patterns:
  - Panic transfer rate: {float(profile.get('panic_transfer_rate', 0))*100:.0f}% (transfers after red arrows)
  - Hold rate after green: {float(profile.get('green_arrow_hold_rate', 0))*100:.0f}%
---"""

        return context

    # =========================================================================
    # AUTOMATIC SYNC
    # =========================================================================

    def sync_manager_decisions(self, user_id: int, fpl_team_id: int, force_update: bool = False) -> Dict:
        """
        Sync all gameweek decisions for a user.
        Backfills missing gameweeks and updates the profile.

        Args:
            user_id: Internal user ID
            fpl_team_id: FPL team ID
            force_update: If True, re-record all gameweeks even if they exist

        Returns:
            Dict with sync status and stats
        """
        logger.info(f"Syncing decisions for user {user_id}, team {fpl_team_id}")

        try:
            # Get finished gameweeks from FPL API
            finished_gws = self.fpl_client.get_finished_gameweeks()
            if not finished_gws:
                logger.warning("No finished gameweeks found")
                return {
                    'success': False,
                    'message': 'No finished gameweeks to sync',
                    'synced': 0,
                    'skipped': 0
                }

            # Get already recorded gameweeks for this user
            recorded_query = """
                SELECT gameweek FROM manager_decisions
                WHERE user_id = %s AND season = %s
            """
            recorded_rows = self.execute_query(recorded_query, (user_id, self.CURRENT_SEASON))
            recorded_gws = {row['gameweek'] for row in recorded_rows}

            synced = 0
            skipped = 0
            errors = 0

            for gw in finished_gws:
                # Skip if already recorded (unless force_update)
                if gw in recorded_gws and not force_update:
                    skipped += 1
                    continue

                # Record this gameweek
                try:
                    success = self.record_gameweek_snapshot(user_id, fpl_team_id, gw)
                    if success:
                        synced += 1
                        logger.info(f"Recorded GW{gw} for user {user_id}")
                    else:
                        errors += 1
                        logger.warning(f"Failed to record GW{gw} for user {user_id}")
                except Exception as e:
                    errors += 1
                    logger.error(f"Error recording GW{gw}: {e}")

            # Update profile if we synced any gameweeks
            profile = None
            if synced > 0:
                try:
                    profile = self.update_profile(user_id)
                    logger.info(f"Updated profile for user {user_id}: {profile.get('manager_archetype', 'unknown')}")
                except Exception as e:
                    logger.error(f"Error updating profile: {e}")

            return {
                'success': True,
                'message': f'Synced {synced} gameweeks',
                'synced': synced,
                'skipped': skipped,
                'errors': errors,
                'total_gws': len(finished_gws),
                'profile': profile
            }

        except Exception as e:
            logger.error(f"Error syncing decisions: {e}")
            return {
                'success': False,
                'message': str(e),
                'synced': 0,
                'skipped': 0
            }

    def get_sync_status(self, user_id: int) -> Dict:
        """
        Get sync status for a user - how many GWs recorded vs available.
        """
        try:
            # Get finished gameweeks
            finished_gws = self.fpl_client.get_finished_gameweeks()
            total_available = len(finished_gws) if finished_gws else 0

            # Get recorded gameweeks
            recorded_query = """
                SELECT COUNT(*) as count FROM manager_decisions
                WHERE user_id = %s AND season = %s
            """
            result = self.execute_query(recorded_query, (user_id, self.CURRENT_SEASON))
            recorded = result[0]['count'] if result else 0

            # Get profile
            profile = self.get_profile(user_id)

            return {
                'recorded_gws': recorded,
                'available_gws': total_available,
                'sync_complete': recorded >= total_available,
                'has_profile': profile is not None,
                'archetype': profile.get('manager_archetype') if profile else None
            }
        except Exception as e:
            logger.error(f"Error getting sync status: {e}")
            return {
                'recorded_gws': 0,
                'available_gws': 0,
                'sync_complete': False,
                'has_profile': False,
                'archetype': None
            }


    # =========================================================================
    # PATIENCE / HOLD DURATION SCORING
    # =========================================================================

    def compute_hold_durations(self, user_id: int, season: str) -> List[Dict]:
        """
        Track hold durations for all completed buy→sell cycles.
        Parses transfers_in/transfers_out JSONB per GW row.
        """
        decisions_query = """
            SELECT gameweek, transfers_in, transfers_out
            FROM manager_decisions
            WHERE user_id = %s AND season = %s
            ORDER BY gameweek ASC
        """
        decisions = self.execute_query(decisions_query, (user_id, season))

        # Parse JSON fields if stored as string
        for d in decisions:
            for field in ['transfers_in', 'transfers_out']:
                val = d.get(field)
                if isinstance(val, str):
                    try:
                        d[field] = json.loads(val)
                    except Exception:
                        logger.warning("corrupt %s JSON in decision row", field, exc_info=True)
                        d[field] = []
                elif val is None:
                    d[field] = []

        # Track when each player was bought: {player_id: (gw, name)}
        portfolio: Dict[int, tuple] = {}
        completed_holds = []

        for d in decisions:
            gw = d['gameweek']

            # Record buys first
            for t in (d.get('transfers_in') or []):
                pid = t.get('player_id')
                name = t.get('name', 'Unknown')
                if pid:
                    portfolio[pid] = (gw, name)

            # Record sells
            for t in (d.get('transfers_out') or []):
                pid = t.get('player_id')
                name = t.get('name', 'Unknown')
                if pid and pid in portfolio:
                    gw_bought, buy_name = portfolio.pop(pid)
                    duration = gw - gw_bought
                    completed_holds.append({
                        'player_id': pid,
                        'player_name': buy_name or name,
                        'gw_bought': gw_bought,
                        'gw_sold': gw,
                        'duration': duration,
                    })

        return completed_holds

    def compute_patience_score(self, user_id: int, season: str) -> Dict:
        """
        Returns patience metrics: avg_hold_duration, patience_class, quick_sells_pct, hold_count.
        """
        holds = self.compute_hold_durations(user_id, season)
        if not holds:
            return {
                'avg_hold_duration': None,
                'patience_class': None,
                'quick_sells_pct': None,
                'hold_count': 0,
                'patient_hold_avg_pts': None,
                'quick_sell_avg_pts': None,
            }

        durations = [h['duration'] for h in holds]
        avg_duration = sum(durations) / len(durations)
        quick_sells = sum(1 for d in durations if d <= 2)
        quick_sells_pct = round(quick_sells / len(holds) * 100, 1)

        if avg_duration > 4:
            patience_class = 'Patient'
        elif avg_duration >= 2:
            patience_class = 'Moderate'
        else:
            patience_class = 'Reactive'

        return {
            'avg_hold_duration': round(avg_duration, 1),
            'patience_class': patience_class,
            'quick_sells_pct': quick_sells_pct,
            'hold_count': len(holds),
            'patient_hold_avg_pts': None,
            'quick_sell_avg_pts': None,
        }

    def check_knee_jerk_risk(
        self,
        user_id: int,
        player_id_to_sell: int,
        current_gw: int,
        season: str
    ) -> Dict:
        """
        Returns {is_recent_buy: bool, gws_held: int, warning: str|None}.
        Warns if the player was bought within the last 2 GWs.
        """
        query = """
            SELECT gameweek, transfers_in
            FROM manager_decisions
            WHERE user_id = %s AND season = %s AND gameweek <= %s
            ORDER BY gameweek DESC
        """
        decisions = self.execute_query(query, (user_id, season, current_gw))

        for d in decisions:
            t_in = d.get('transfers_in')
            if isinstance(t_in, str):
                try:
                    t_in = json.loads(t_in)
                except Exception:
                    logger.warning("corrupt transfers_in JSON in decision row", exc_info=True)
                    t_in = []
            if not t_in:
                continue

            for t in t_in:
                if t.get('player_id') == player_id_to_sell:
                    gw_bought = d['gameweek']
                    gws_held = current_gw - gw_bought
                    player_name = t.get('name', 'this player')
                    if gws_held <= 2:
                        warning = (
                            f"You bought {player_name} {gws_held} GW(s) ago. "
                            "Their underlying numbers haven't changed significantly — consider holding."
                        )
                        return {'is_recent_buy': True, 'gws_held': gws_held, 'warning': warning}
                    else:
                        return {'is_recent_buy': False, 'gws_held': gws_held, 'warning': None}

        return {'is_recent_buy': False, 'gws_held': 0, 'warning': None}


# Convenience function for quick access
def get_dna_service() -> ManagerDNAService:
    """Get a ManagerDNAService instance"""
    return ManagerDNAService()


# CLI for testing
if __name__ == "__main__":
    print("Testing Manager DNA Service")
    print("=" * 50)

    service = ManagerDNAService()

    # Test user creation
    print("\nTesting user creation...")
    user_id = service.create_or_get_user("test@example.com", 12345)
    print(f"User ID: {user_id}")

    # Test profile (will be empty without recorded decisions)
    print("\nTesting profile retrieval...")
    profile = service.get_profile(user_id)
    print(f"Profile: {profile}")

    # Test AI context
    print("\n" + "=" * 50)
    print("AI Context:")
    print(service.get_dna_context_for_ai(user_id))
