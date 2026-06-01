"""
Marketing Phase 1 — daily referrer alert.

Surfaces NEW external referrer domains seen in the last N hours that
aren't yet recorded in known_referrers. Updates known_referrers with
current-window counts so subsequent runs only flag actually-new sources.

Designed to run as a daily cron in render.yaml — Render's job logs are
the alert channel until a webhook (Slack/Discord/email) is added.

Usage:
    python scripts/referrer_alert.py
        Default: 24-hour lookback window.

    python scripts/referrer_alert.py --hours 168
        Weekly digest mode.

    python scripts/referrer_alert.py --dry-run
        Print findings without upserting known_referrers (safe to re-run).
"""
import sys
import argparse
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).parent.parent))

from dotenv import load_dotenv
load_dotenv()

from services.db import execute as db_execute, execute_write

# Internal / synthetic referrers we never want to alert on
EXCLUDE_DOMAINS = {
    'fanap.onrender.com', 'fanap.sbs', 'fanap.app',
    'localhost', '127.0.0.1', '127.0.0.1:5001',
}

# Exclude bare IP addresses — these are scanners/bots, not real referrers
_IP_PATTERN = __import__('re').compile(r'^\d{1,3}(\.\d{1,3}){3}(:\d+)?$')


def extract_domain(url: str) -> str:
    if not url:
        return ''
    try:
        host = (urlparse(url).netloc or '').lower()
        if host.startswith('www.'):
            host = host[4:]
        return host
    except Exception:
        return ''


def main():
    parser = argparse.ArgumentParser(description='Daily referrer alert')
    parser.add_argument('--hours', type=int, default=24, help='Lookback window in hours')
    parser.add_argument('--dry-run', action='store_true', help='Print without DB upsert')
    args = parser.parse_args()

    print('=' * 70)
    print(f'REFERRER ALERT — last {args.hours}h')
    print(f'Run at: {datetime.utcnow().isoformat()}Z')
    print('=' * 70)

    seen_rows = db_execute(
        f"""
        SELECT referrer, COUNT(*) AS hits
        FROM page_views
        WHERE created_at > NOW() - INTERVAL '{int(args.hours)} hours'
          AND referrer IS NOT NULL AND referrer != ''
        GROUP BY referrer
        """,
        None,
    )

    domain_hits: dict = {}
    for r in seen_rows:
        d = extract_domain(r['referrer'])
        if not d or d in EXCLUDE_DOMAINS or _IP_PATTERN.match(d):
            continue
        domain_hits[d] = domain_hits.get(d, 0) + r['hits']

    if not domain_hits:
        print('No external referrer traffic in window.')
        return

    known = {r['domain'] for r in db_execute('SELECT domain FROM known_referrers', None)}
    new_domains = {d: h for d, h in domain_hits.items() if d not in known}
    repeat_domains = {d: h for d, h in domain_hits.items() if d in known}

    if new_domains:
        print(f'\nNEW REFERRERS ({len(new_domains)}):')
        for d, h in sorted(new_domains.items(), key=lambda x: -x[1]):
            print(f'  +{h:>4} hits  {d}')
    else:
        print('\nNo new referrer domains in window.')

    if repeat_domains:
        print(f'\nKnown referrers active ({len(repeat_domains)}), top 10:')
        for d, h in sorted(repeat_domains.items(), key=lambda x: -x[1])[:10]:
            print(f'   {h:>4} hits  {d}')

    if args.dry_run:
        print(f'\n[dry-run] {len(new_domains)} new domain(s) would be added to known_referrers.')
        return

    for d, h in domain_hits.items():
        try:
            execute_write(
                """
                INSERT INTO known_referrers (domain, first_seen, last_seen, visit_count)
                VALUES (%s, NOW(), NOW(), %s)
                ON CONFLICT (domain) DO UPDATE SET
                    last_seen = NOW(),
                    visit_count = known_referrers.visit_count + EXCLUDED.visit_count
                """,
                (d, h),
            )
        except Exception as e:
            print(f'  warn: upsert failed for {d}: {e}')

    print(f'\n{len(new_domains)} new domain(s) added to known_referrers.')


if __name__ == '__main__':
    main()
