"""
Admin routes - Analytics dashboard (secret key protected)
Access via /admin/analytics?key=<ADMIN_SECRET_KEY>
"""
import os
import hmac
from flask import Blueprint, render_template, request, session, redirect, url_for

admin_bp = Blueprint('admin', __name__)

ADMIN_SECRET = os.getenv('ADMIN_SECRET_KEY', '')


def _is_admin() -> bool:
    # Once authenticated, store in session so you don't need the key on every click
    if session.get('is_admin'):
        return True
    # Accept key via POST body or X-Admin-Key header only (not URL params — avoids logs/history)
    key = request.form.get('key', '') or request.headers.get('X-Admin-Key', '')
    if ADMIN_SECRET and key and hmac.compare_digest(key, ADMIN_SECRET):
        session['is_admin'] = True
        return True
    return False


@admin_bp.route('/admin/analytics')
def analytics():
    if not _is_admin():
        return redirect(url_for('index'))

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
    except Exception as e:
        # Table might not exist yet
        return render_template(
            'admin_analytics.html',
            error=str(e),
            growth={}, daily=[], top_pages=[], top_referrers=[],
            connection={}, countries=[], total_views=0,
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
        active_page='admin',
    )


@admin_bp.route('/admin/predictions')
def predictions():
    if not _is_admin():
        return redirect(url_for('index'))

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
    except Exception as e:
        return render_template(
            'admin_predictions.html',
            error=str(e),
            summary={}, by_position=[], by_fdr=[], by_price=[],
            mispredictions=[], latest_gw=None, season=season,
            multipliers=[],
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
        active_page='admin',
    )
