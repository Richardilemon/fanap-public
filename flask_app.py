"""
Fanap - Flask Application
FPL Analytics Dashboard
"""
import os
import time
import logging
from flask import Flask, render_template, redirect, url_for, g, request, session
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

# Create Flask app
app = Flask(__name__)

# Resolve client IP correctly behind Render's single reverse-proxy hop.
# x_for=1 tells Werkzeug to trust exactly one X-Forwarded-For entry, so
# request.remote_addr becomes the real client IP instead of the proxy IP.
from werkzeug.middleware.proxy_fix import ProxyFix
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

# Canonical host: send the Render default domain to the real domain so the
# *.onrender.com URL can't shadow it (SEO duplication, and url_for(_external=True)
# payment success URLs then use the right host). Env-gated so it never fires
# locally; only the *.onrender.com host is redirected, so there is no loop risk on
# the canonical domain or localhost. GET/HEAD only, so provider webhooks (POST to
# onrender.com, if any are still pointed there) are never broken.
CANONICAL_HOST = os.getenv('CANONICAL_HOST')  # set to "fanap.sbs" in Render env


@app.before_request
def _enforce_canonical_host():
    if not CANONICAL_HOST or request.method not in ('GET', 'HEAD'):
        return
    host = request.host.split(':')[0]
    if host and host != CANONICAL_HOST and host.endswith('onrender.com'):
        target = f"https://{CANONICAL_HOST}{request.path}"
        if request.query_string:
            target += '?' + request.query_string.decode()
        return redirect(target, code=301)

if os.getenv('SENTRY_DSN'):
    import sentry_sdk
    from sentry_sdk.integrations.flask import FlaskIntegration
    sentry_sdk.init(
        dsn=os.getenv('SENTRY_DSN'),
        integrations=[FlaskIntegration()],
        traces_sample_rate=0.1,
    )

# FLASK_SECRET_KEY is required. For local dev without a persisted value,
# set FLASK_DEV_SECRET_KEY=1 to auto-generate an ephemeral key (sessions will
# be invalidated on every restart — that's intentional).
_WEAK_SECRETS = {'', 'dev-secret-key-local-only', 'changeme', 'secret', 'test'}
_secret_key = os.getenv('FLASK_SECRET_KEY', '').strip()
if _secret_key in _WEAK_SECRETS:
    _secret_key = ''
if not _secret_key:
    if os.environ.get('FLASK_DEV_SECRET_KEY') == '1':
        import secrets as _secrets_mod
        _secret_key = _secrets_mod.token_urlsafe(48)
        import logging as _logging
        _logging.getLogger(__name__).warning(
            "FLASK_SECRET_KEY not set; generated ephemeral dev key. "
            "Sessions will not persist across restarts."
        )
    else:
        raise RuntimeError(
            "FLASK_SECRET_KEY is required (min 32 chars, not a known dev value). "
            "For local development, set FLASK_DEV_SECRET_KEY=1 to auto-generate one."
        )
if len(_secret_key) < 32:
    raise RuntimeError("FLASK_SECRET_KEY must be at least 32 characters")
app.config['SECRET_KEY'] = _secret_key

# Session cookie hardening
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
# Secure cookies in production (behind HTTPS); off for local dev.
app.config['SESSION_COOKIE_SECURE'] = os.environ.get('FLASK_ENV') == 'production'

# CSRF protection — applies to every unsafe-method route by default.
# Signature-verified webhook endpoints are exempted below via csrf.exempt().
from flask_wtf.csrf import CSRFProtect
app.config['WTF_CSRF_TIME_LIMIT'] = None  # token valid for session lifetime
csrf = CSRFProtect(app)

# Register blueprints
from routes.league import league_bp
from routes.fixtures import fixtures_bp
from routes.analysis import analysis_bp
from routes.my_team import my_team_bp
from routes.scout import scout_bp
from routes.transfers import transfers_bp
from routes.settings import settings_bp
from routes.rival import rival_bp
from routes.subscription import subscription_bp
from routes.admin import admin_bp
from routes.press_conferences import press_conferences_bp
from routes.legal import legal_bp
from routes.onboarding import onboarding_bp
from routes.captain import captain_bp
from routes.recap import recap_bp
from routes.intel_api import intel_api_bp
from routes.telegram_webhook import telegram_webhook_bp
from routes.share import share_bp
from routes.squad_builder import squad_builder_bp
from routes.report_card import report_card_bp

app.register_blueprint(league_bp)
app.register_blueprint(fixtures_bp)
app.register_blueprint(analysis_bp)
app.register_blueprint(my_team_bp)
app.register_blueprint(scout_bp)
app.register_blueprint(transfers_bp)
app.register_blueprint(settings_bp)
app.register_blueprint(rival_bp)
app.register_blueprint(subscription_bp)
app.register_blueprint(admin_bp)
app.register_blueprint(press_conferences_bp)
app.register_blueprint(legal_bp)
app.register_blueprint(onboarding_bp)
app.register_blueprint(captain_bp)
app.register_blueprint(recap_bp)
app.register_blueprint(intel_api_bp)
app.register_blueprint(telegram_webhook_bp)
app.register_blueprint(share_bp)
app.register_blueprint(squad_builder_bp)
app.register_blueprint(report_card_bp)

# Exempt webhook endpoints from CSRF — these are verified by HMAC signature
# and must be callable by Polar / NOWPayments without any session cookie.
from routes.subscription import polar_webhook, nowpayments_webhook
csrf.exempt(polar_webhook)
csrf.exempt(nowpayments_webhook)

from routes.intel_api import trigger as intel_trigger
from routes.telegram_webhook import telegram_webhook as tg_webhook
csrf.exempt(intel_trigger)
csrf.exempt(tg_webhook)

# ---- Analytics tracking paths to skip ----
_ANALYTICS_SKIP_PREFIXES = ('/static/', '/api/', '/admin/')


@app.before_request
def _analytics_start_timer():
    g.start_time = time.time()


@app.after_request
def _analytics_track(response):
    # Only track GET page requests that returned HTML
    if request.method != 'GET':
        return response
    if any(request.path.startswith(p) for p in _ANALYTICS_SKIP_PREFIXES):
        return response
    if request.path.startswith('/favicon'):
        return response
    # Only track successful page responses
    if response.status_code != 200:
        return response

    try:
        from services.analytics_tracker import get_analytics_tracker

        # Reuse session_fingerprint pattern from subscription_service
        fp = session.get('session_fingerprint')
        if not fp:
            import uuid
            fp = str(uuid.uuid4())
            session['session_fingerprint'] = fp

        elapsed_ms = int((time.time() - getattr(g, 'start_time', time.time())) * 1000)
        tracker = get_analytics_tracker()
        # ProxyFix (configured above) resolves the real client IP into remote_addr.
        real_ip = request.remote_addr or '127.0.0.1'

        tracker.log_page_view(
            session_id=fp,
            path=request.path,
            ip=real_ip,
            user_agent=request.headers.get('User-Agent'),
            referrer=request.referrer,
            user_id=session.get('user_id'),
            is_authenticated='fpl_team_id' in session,
            response_time_ms=elapsed_ms,
            accept_language=request.headers.get('Accept-Language', ''),
            utm_source=request.args.get('utm_source'),
            utm_medium=request.args.get('utm_medium'),
            utm_campaign=request.args.get('utm_campaign'),
        )
    except Exception:
        # Analytics must never break the app
        logger.warning("analytics page-view tracking failed", exc_info=True)

    return response


@app.route('/')
def index():
    """Home page - landing page"""
    # Public track record for the credibility band; hidden if unavailable.
    accuracy_summary = None
    try:
        from services.prediction_feedback import get_prediction_feedback_service
        from services.season import get_current_season
        accuracy_summary = get_prediction_feedback_service().get_accuracy_summary(get_current_season())
        if not accuracy_summary or not accuracy_summary.get('sample_size'):
            accuracy_summary = None
    except Exception:
        logger.warning("landing accuracy summary unavailable", exc_info=True)
        accuracy_summary = None

    # Off-season kickoff countdown target (no FPL "next GW" deadline exists during
    # the summer gap). Single source of truth in services.season.
    try:
        from services.season import get_season_kickoff_iso
        kickoff_iso = get_season_kickoff_iso()
    except Exception:
        logger.warning("season kickoff countdown unavailable", exc_info=True)
        kickoff_iso = None

    # Absolute URLs for social/OG share cards. Prefer the canonical host so shares
    # always resolve to https://fanap.sbs/... regardless of the request host.
    base_url = f"https://{CANONICAL_HOST}" if CANONICAL_HOST else request.url_root.rstrip('/')
    og_image_url = f"{base_url}{url_for('static', filename='marketing/05_hero_og_1200x630.png')}"
    page_url = f"{base_url}/"

    return render_template(
        'landing.html',
        accuracy_summary=accuracy_summary,
        kickoff_iso=kickoff_iso,
        og_image_url=og_image_url,
        page_url=page_url,
    )


@app.route('/world-cup')
def world_cup_retired():
    # The World Cup watch-list page was retired after the tournament; keep the
    # URL alive so old tweet/UTM links land on the homepage instead of a 404.
    return redirect(url_for('index', **request.args), code=301)


@app.route('/dashboard')
def dashboard():
    """Main dashboard page with real data"""
    from flask import session
    from datetime import datetime
    from services.fpl_data import get_fpl_service
    from scripts.fpl_api_client import FPLAPIClient

    service = get_fpl_service()
    current_gw = service.get_current_gameweek()

    # Get next deadline
    next_deadline = service.get_next_deadline()
    deadline_countdown = None
    if next_deadline and next_deadline.get('deadline'):
        deadline = next_deadline['deadline']
        now = datetime.now(deadline.tzinfo) if deadline.tzinfo else datetime.now()
        delta = deadline - now
        if delta.total_seconds() > 0:
            days = delta.days
            hours = delta.seconds // 3600
            minutes = (delta.seconds % 3600) // 60
            if days > 0:
                deadline_countdown = f"{days}d {hours}h {minutes}m"
            elif hours > 0:
                deadline_countdown = f"{hours}h {minutes}m"
            else:
                deadline_countdown = f"{minutes}m"

    # Get top performers for current gameweek from FPL API (most up-to-date)
    top_performers = []
    try:
        client = FPLAPIClient()
        bootstrap = client.get_bootstrap_static()
        if bootstrap:
            players = bootstrap.get('elements', [])
            teams_map = {t['id']: t for t in bootstrap.get('teams', [])}
            positions = {1: 'GK', 2: 'DEF', 3: 'MID', 4: 'FWD'}

            # Sort by event_points (current gameweek points)
            sorted_players = sorted(players, key=lambda x: x.get('event_points', 0), reverse=True)

            for p in sorted_players[:4]:
                if p.get('event_points', 0) > 0:
                    team_info = teams_map.get(p.get('team'), {})
                    top_performers.append({
                        'player_name': p.get('web_name'),
                        'team': team_info.get('short_name', '???'),
                        'position': positions.get(p.get('element_type'), '???'),
                        'gw_points': p.get('event_points', 0),
                        'goals_scored': p.get('goals_scored', 0),
                        'assists': p.get('assists', 0),
                        'bonus': p.get('bonus', 0),
                    })
    except Exception:
        # Fallback to database if API fails
        logger.warning("live top-performers fetch failed; falling back to DB", exc_info=True)
        top_performers = service.get_top_gw_performers(current_gw, limit=4) or []

    # Get upcoming fixtures
    upcoming_fixtures = service.get_fixtures_by_gameweek(current_gw + 1)

    # Get player ID map for watchlist status
    try:
        client = FPLAPIClient()
        bootstrap = client.get_bootstrap_static()
        name_to_id = {}
        if bootstrap:
            for p in bootstrap.get('elements', []):
                name_to_id[p.get('web_name', '').lower()] = p['id']

        # Add watchlist status to top performers
        user_watchlist = session.get('watchlist', [])
        for player in top_performers:
            player_name = player.get('player_name', '').lower()
            player['player_id'] = name_to_id.get(player_name)
            player['in_watchlist'] = player.get('player_id') in user_watchlist
    except Exception:
        logger.warning("watchlist status enrichment failed", exc_info=True)

    # Initialize user-specific data
    summary = None
    watchlist = []
    leagues = []

    dna_archetype = None
    user_id = session.get('user_id')
    if user_id:
        try:
            # Try pre-computed insight first (fast path), fall back to live computation
            profile = None
            try:
                from services.computed_insights import get_insight
                profile = get_insight(user_id, current_gw, 'dna')
            except Exception:
                logger.warning("precomputed DNA insight lookup failed; using live computation", exc_info=True)
            if not profile:
                from services.manager_dna import get_dna_service
                profile = get_dna_service().get_profile(user_id)
            if profile and profile.get('manager_archetype'):
                from services.manager_dna import get_archetype_display
                display = get_archetype_display(profile['manager_archetype'])
                # confidence_score may be a Decimal (live) or a string (the
                # computed_insights fast-path JSON-stringifies Decimals) — coerce
                # so the template's (confidence * 100) maths doesn't fall to 0.
                try:
                    confidence = float(profile.get('confidence_score') or 0)
                except (TypeError, ValueError):
                    confidence = 0.0
                dna_archetype = {**display, 'confidence': confidence}
        except Exception:
            logger.warning("manager DNA archetype unavailable for dashboard", exc_info=True)

    # Public track record — last-N scored predictions (trust/credibility strip).
    # Hidden in the template when None/empty.
    accuracy_summary = None
    try:
        from services.prediction_feedback import get_prediction_feedback_service
        from services.season import get_current_season
        accuracy_summary = get_prediction_feedback_service().get_accuracy_summary(get_current_season())
        if not accuracy_summary or not accuracy_summary.get('sample_size'):
            accuracy_summary = None
    except Exception:
        logger.warning("dashboard accuracy summary unavailable", exc_info=True)
        accuracy_summary = None

    # If team is connected, get user data
    if 'fpl_team_id' in session:
        team_id = session['fpl_team_id']
        client = FPLAPIClient()

        try:
            # Get team info and transfers data
            team_info = client.get_team_info(team_id)
            current_event = next((e for e in (bootstrap or {}).get('events', []) if e['id'] == current_gw), None)
            gw_finished = current_event and current_event.get('finished', False)
            my_team_data = client.get_team_picks(team_id, current_gw)
            if gw_finished:
                next_picks = client.get_team_picks(team_id, current_gw + 1)
                if next_picks and next_picks.get('picks'):
                    my_team_data = next_picks
            entry_history = my_team_data.get('entry_history', {}) if my_team_data else {}

            # Get free transfers info
            ft_info = client.get_free_transfers(team_id)

            if team_info:
                summary = {
                    'total_points': team_info.get('summary_overall_points', 0),
                    'overall_rank': team_info.get('summary_overall_rank', 0),
                    'team_value': entry_history.get('value', 0) / 10 if entry_history.get('value') else 0,
                    'bank': entry_history.get('bank', 0) / 10 if entry_history.get('bank') else 0,
                    'gw_points': entry_history.get('points', 0),
                    'free_transfers': ft_info.get('free_transfers', 1),
                    'remaining_transfers': ft_info.get('remaining_transfers', 1),
                    'transfers_made': ft_info.get('transfers_made_this_gw', 0),
                    'ft_status': ft_info.get('status', ''),
                    'ft_banked': ft_info.get('banked', False),
                    'points_hit': ft_info.get('points_hit', 0),
                    'chip_active': ft_info.get('chip_active', False),
                }

                # Get leagues
                leagues_data = team_info.get('leagues', {})
                for league in leagues_data.get('classic', [])[:5]:
                    if league.get('league_type') != 's' or league.get('rank_count', 0) <= 100000:
                        leagues.append({
                            'name': league.get('name'),
                            'rank': league.get('entry_rank'),
                        })

            # Get watchlist
            watchlist_ids = session.get('watchlist', [])
            if watchlist_ids:
                bootstrap = client.get_bootstrap_static()
                if bootstrap:
                    players_map = {p['id']: p for p in bootstrap.get('elements', [])}
                    teams_map = {t['id']: t for t in bootstrap.get('teams', [])}
                    for pid in watchlist_ids[:5]:
                        player_info = players_map.get(pid)
                        if player_info:
                            team_info_player = teams_map.get(player_info.get('team'), {})
                            net_transfers = player_info.get('transfers_in_event', 0) - player_info.get('transfers_out_event', 0)
                            watchlist.append({
                                'name': player_info.get('web_name', 'Unknown'),
                                'team': team_info_player.get('short_name', '???'),
                                'form': player_info.get('form', '0.0'),
                                'is_rising': net_transfers > 50000,
                                'is_falling': net_transfers < -50000,
                            })
        except Exception:
            logger.warning("dashboard user team data (summary/leagues/watchlist) failed", exc_info=True)

    return render_template(
        'dashboard.html',
        top_performers=top_performers or [],
        upcoming_fixtures=upcoming_fixtures or [],
        summary=summary,
        watchlist=watchlist,
        leagues=leagues,
        deadline_countdown=deadline_countdown,
        dna_archetype=dna_archetype,
        accuracy_summary=accuracy_summary,
        active_page='dashboard'
    )


def _get_cached_gw_context():
    """Get cached gameweek context (shared across all requests)"""
    from services.cache import cached

    def _fetch():
        from datetime import datetime
        from services.fpl_data import get_fpl_service
        from scripts.fpl_api_client import FPLAPIClient
        from services.season import is_offseason as _is_offseason

        service = get_fpl_service()
        current_gw = service.get_current_gameweek()

        gw_finished = False
        next_gw = None
        deadline_countdown = None
        deadline_iso = None
        is_off = False

        try:
            client = FPLAPIClient()
            bootstrap = client.get_bootstrap_static()
            if bootstrap:
                # Offseason gap: season finished (every event done, no 'next')
                # or preseason before fixtures publish. FPL leaves the final GW
                # flagged is_current=True through the gap, so without this the
                # UI shows "GW38 live" for months.
                is_off = _is_offseason(bootstrap)
                for event in bootstrap.get('events', []):
                    if event['id'] == current_gw:
                        # FPL sets finished=True only after bonus points are allocated
                        # (can lag 1-2 days). Also treat as finished if deadline has
                        # passed and FPL has marked a next GW as is_next.
                        gw_finished = event.get('finished', False)
                        # Don't override: if FPL says this GW is still current, it's
                        # live (matches in progress) even if the deadline has passed.
                        if not gw_finished and not event.get('is_current', False):
                            deadline_str = event.get('deadline_time', '')
                            if deadline_str:
                                try:
                                    dl = datetime.fromisoformat(deadline_str.replace('Z', '+00:00'))
                                    if datetime.now(dl.tzinfo) > dl:
                                        # Deadline passed and GW is no longer current —
                                        # mark as finished if a next GW is queued
                                        gw_finished = any(
                                            e.get('is_next') for e in bootstrap.get('events', [])
                                        )
                                except Exception:
                                    logger.warning("deadline parse failed for GW %s", current_gw, exc_info=True)
                    if event.get('is_next'):
                        next_gw = event['id']
                        deadline_str = event.get('deadline_time')
                        if deadline_str:
                            deadline_iso = deadline_str  # Store raw ISO string for JS
                            next_deadline = datetime.fromisoformat(deadline_str.replace('Z', '+00:00'))
                            now_dt = datetime.now(next_deadline.tzinfo)
                            delta = next_deadline - now_dt
                            if delta.total_seconds() > 0:
                                days = delta.days
                                hours = delta.seconds // 3600
                                minutes = (delta.seconds % 3600) // 60
                                if days > 0:
                                    deadline_countdown = f"{days}d {hours}h {minutes}m"
                                elif hours > 0:
                                    deadline_countdown = f"{hours}h {minutes}m"
                                else:
                                    deadline_countdown = f"{minutes}m"
        except Exception:
            logger.warning("gameweek status fetch failed", exc_info=True)

        return {
            'current_gameweek': current_gw,
            'gw_finished': gw_finished,
            'next_gameweek': next_gw,
            'deadline_countdown': deadline_countdown,
            'deadline_iso': deadline_iso,
            'is_offseason': is_off,
            'season': service.CURRENT_SEASON,
        }

    return cached('gw_context', _fetch, ttl=60)


@app.context_processor
def inject_globals():
    """Inject global variables into all templates"""
    from flask import session

    # Get cached gameweek context (doesn't change per-user)
    context = _get_cached_gw_context().copy()

    # Add user-specific data (not cached)
    manager_name = None
    team_name = None
    if 'fpl_team_id' in session:
        from scripts.fpl_api_client import FPLAPIClient
        try:
            client = FPLAPIClient()
            team_info = client.get_team_info(session['fpl_team_id'])
            if team_info:
                manager_name = f"{team_info.get('player_first_name', '')} {team_info.get('player_last_name', '')}".strip()
                team_name = team_info.get('name', '')
        except Exception:
            logger.warning("team info lookup failed for navbar context", exc_info=True)

    # Subscription status
    user_subscription = None
    is_premium = False
    trial_days_remaining = None
    is_admin = session.get('is_admin', False)
    user_id = session.get('user_id')
    try:
        from services.subscription_service import get_subscription_service, session_has_premium_access
        sub_svc = get_subscription_service()
        # Admins and comp-email owners count as premium even without a subscription row.
        is_premium = session_has_premium_access()
        if user_id:
            user_subscription = sub_svc.get_user_subscription(user_id)
            if user_subscription and user_subscription.get('plan') == 'free_trial':
                trial_days_remaining = sub_svc.get_trial_days_remaining(user_id)
    except Exception:
        # Premium gating silently degrades to free tier if this fails — log it.
        logger.exception("subscription status lookup failed for user %s", user_id)

    # Experience level (for progressive stats + adaptive Scout)
    experience_level = session.get('experience_level', 'intermediate')

    # Resume banner for beginners who are mid-tour
    show_resume_banner = False
    try:
        from services.onboarding import get_onboarding_service
        onboarding_svc = get_onboarding_service()
        show_resume_banner = (onboarding_svc.needs_onboarding_redirect(user_id, session) == "resume")
    except Exception:
        logger.warning("onboarding resume-banner check failed", exc_info=True)

    # Tooltip definitions (serialised for window.FANAP_TIPS)
    import json as _json
    try:
        from services.learning_content import TOOLTIP_DEFINITIONS
        tooltip_json = _json.dumps(TOOLTIP_DEFINITIONS)
    except Exception:
        logger.warning("tooltip definitions unavailable", exc_info=True)
        tooltip_json = '{}'

    context.update({
        'manager_name': manager_name,
        'team_name': team_name,
        'team_connected': 'fpl_team_id' in session,
        'demo_mode': session.get('demo_mode', False),
        'subscription': user_subscription,
        'is_premium': is_premium,
        'is_admin': is_admin,
        'trial_days_remaining': trial_days_remaining,
        'experience_level': experience_level,
        'tooltip_json': tooltip_json,
        'show_resume_banner': show_resume_banner,
    })

    return context


# FDR color helper for templates
@app.template_filter('fdr_color')
def fdr_color_filter(difficulty):
    """Return Tailwind CSS classes for fixture difficulty"""
    colors = {
        1: 'bg-fdr-2 text-black',  # Very easy - green
        2: 'bg-fdr-2 text-black',  # Easy - green
        3: 'bg-fdr-3 text-black',  # Medium - yellow/gray
        4: 'bg-fdr-4 text-white',  # Hard - red
        5: 'bg-fdr-5 text-white',  # Very hard - dark red
    }
    return colors.get(difficulty, 'bg-gray-500 text-white')


@app.template_filter('fdr_border')
def fdr_border_filter(difficulty):
    """Return border color for fixture difficulty"""
    colors = {
        1: 'border-l-[#0bda50]',  # Green
        2: 'border-l-[#0bda50]',  # Green
        3: 'border-l-[#9cbaba]',  # Gray
        4: 'border-l-[#ef4444]',  # Red
        5: 'border-l-[#ef4444]',  # Red
    }
    return colors.get(difficulty, 'border-l-gray-500')


@app.route('/api/task/<task_id>')
def task_status(task_id):
    from flask import jsonify
    from services.task_queue import get_status
    # Tasks are owner-bound to the session fingerprint (F-23).
    return jsonify(get_status(task_id, owner=session.get('session_fingerprint')))


if __name__ == '__main__':
    # Debug is opt-in only; never default-on. In production, Gunicorn is used
    # and this block does not run.
    app.run(
        debug=os.environ.get('FLASK_DEBUG') == '1',
        host=os.environ.get('FLASK_HOST', '127.0.0.1'),
        port=int(os.environ.get('PORT', 5001))
    )
