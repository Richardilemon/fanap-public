"""
Admin routes - Analytics dashboard (email-whitelist protected)
"""
import os
from flask import Blueprint, render_template, session, redirect, url_for

admin_bp = Blueprint('admin', __name__)

# Comma-separated list of allowed admin emails
ADMIN_EMAILS = [e.strip().lower() for e in os.getenv('ADMIN_EMAILS', '').split(',') if e.strip()]


def _is_admin() -> bool:
    email = session.get('user_email', '').lower()
    return email != '' and email in ADMIN_EMAILS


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
