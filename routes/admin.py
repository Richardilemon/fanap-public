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
    # Once authenticated via ?key=, store in session so you don't need it on every click
    if session.get('is_admin'):
        return True
    key = request.args.get('key', '')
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
