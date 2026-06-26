"""
Admin routes — analytics & prediction dashboards (protected).

Authentication:
- POST /admin/login with form field `key` = ADMIN_SECRET_KEY.
- On success, session['is_admin']=True is set (signed cookie).
- Session is cleared before setting the flag to prevent fixation attacks.
- GET /admin/logout clears the admin flag.

The previous URL-query-param auth (?key=...) has been removed because
query strings are logged to access logs, browser history, and Referer
headers — a high-risk leak vector.
"""
import os
import hmac
import logging
from functools import wraps
from flask import (
    Blueprint, render_template, request, session, redirect, url_for, flash, abort
)

logger = logging.getLogger(__name__)

admin_bp = Blueprint('admin', __name__)

ADMIN_SECRET = os.getenv('ADMIN_SECRET_KEY', '')
_ADMIN_MIN_KEY_LEN = 16


def _is_admin() -> bool:
    return bool(session.get('is_admin'))


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not _is_admin():
            return redirect(url_for('admin.login'))
        return view(*args, **kwargs)
    return wrapped


@admin_bp.after_request
def _harden_admin_response(response):
    # Don't leak admin URLs to external/cross-origin destinations, but DO send
    # the Referer on same-origin requests — Flask-WTF's WTF_CSRF_SSL_STRICT
    # rejects secure POSTs with a missing Referer, so 'no-referrer' here broke
    # the admin login form. 'same-origin' keeps the no-leak intent and fixes it.
    response.headers['Referrer-Policy'] = 'same-origin'
    response.headers['Cache-Control'] = 'no-store, max-age=0'
    response.headers['X-Frame-Options'] = 'DENY'
    return response


@admin_bp.route('/admin/login', methods=['GET', 'POST'])
def login():
    # If admin secret is not configured or too weak, fail closed.
    if not ADMIN_SECRET or len(ADMIN_SECRET) < _ADMIN_MIN_KEY_LEN:
        logger.error(
            "Admin login attempted but ADMIN_SECRET_KEY is missing or "
            f"shorter than {_ADMIN_MIN_KEY_LEN} chars. Admin is disabled."
        )
        abort(404)

    if _is_admin():
        return redirect(url_for('admin.analytics'))

    if request.method == 'POST':
        provided = request.form.get('key', '') or ''
        if provided and hmac.compare_digest(provided, ADMIN_SECRET):
            # Clear session contents to prevent session fixation — any pre-set
            # values from an attacker-planted cookie are dropped on login.
            session.clear()
            session['is_admin'] = True
            session.permanent = False  # browser-session lifetime for admin
            logger.info("Admin login success")
            return redirect(url_for('admin.analytics'))
        # Generic error — don't leak whether key is short/missing/wrong.
        raw_ip = request.headers.get('X-Forwarded-For') or request.remote_addr or ''
        safe_ip = raw_ip.replace('\n', ' ').replace('\r', ' ')[:64]
        logger.warning(f"Admin login failure from ip={safe_ip!r}")
        flash('Invalid key.', 'error')
        # Constant-ish timing: compare_digest already handles string compare.

    return render_template('admin_login.html', active_page='admin')


@admin_bp.route('/admin/logout', methods=['POST', 'GET'])
def logout():
    session.pop('is_admin', None)
    flash('Logged out.', 'info')
    return redirect(url_for('admin.login'))


@admin_bp.route('/admin/analytics', methods=['GET'])
@admin_required
def analytics():
    from services.analytics_tracker import get_analytics_tracker
    tracker = get_analytics_tracker()

    try:
        growth = tracker.get_growth_summary()
        daily = tracker.get_daily_uniques(30)
        top_pages = tracker.get_top_pages(7)
        top_referrers = tracker.get_top_referrers(7)
        connection = tracker.get_connection_rate(7)
        countries = tracker.get_country_breakdown(7)
        total_views = tracker.get_total_views(7)
        utm = tracker.get_top_utm(7)
    except Exception as e:
        logger.error(f"Admin analytics load error: {e}")
        return render_template(
            'admin_analytics.html',
            error='Unable to load analytics.',
            growth={}, daily=[], top_pages=[], top_referrers=[],
            connection={}, countries=[], total_views=0, utm={},
            active_page='admin',
        )

    return render_template(
        'admin_analytics.html',
        growth=growth,
        daily=daily,
        top_pages=top_pages,
        top_referrers=top_referrers,
        connection=connection,
        countries=countries,
        total_views=total_views,
        utm=utm,
        active_page='admin',
    )


@admin_bp.route('/admin/predictions')
@admin_required
def predictions():
    from services.prediction_feedback import get_prediction_feedback_service
    from scripts.utils.infer_season import infer_season
    service = get_prediction_feedback_service()
    season = infer_season()

    try:
        summary = service.get_accuracy_summary(season)
        by_position = service.get_accuracy_by_position(season)
        by_fdr = service.get_accuracy_by_fdr(season)
        by_price = service.get_accuracy_by_price_tier(season)
        latest_gw = service.get_latest_scored_gameweek(season)
        mispredictions = service.get_top_mispredictions(season, latest_gw) if latest_gw else []
        multipliers = service.get_current_multipliers(season)
        model_comparison = service.get_model_comparison(season)
    except Exception as e:
        logger.error(f"Admin predictions load error: {e}")
        return render_template(
            'admin_predictions.html',
            error='Unable to load predictions.',
            summary={}, by_position=[], by_fdr=[], by_price=[],
            mispredictions=[], latest_gw=None, season=season,
            multipliers=[],
            model_comparison={'overall': {}, 'by_gameweek': []},
            active_page='admin',
        )

    return render_template(
        'admin_predictions.html',
        summary=summary,
        by_position=by_position,
        by_fdr=by_fdr,
        by_price=by_price,
        mispredictions=mispredictions,
        latest_gw=latest_gw,
        season=season,
        multipliers=multipliers,
        model_comparison=model_comparison,
        active_page='admin',
    )
