"""
Intel pipeline API — protected trigger endpoints for scheduled agents.

Authentication: Authorization: Bearer <INTEL_API_SECRET>
"""
import hmac
import logging
import os

from flask import Blueprint, jsonify, request

logger = logging.getLogger(__name__)

intel_api_bp = Blueprint('intel_api', __name__)

_INTEL_SECRET = os.getenv('INTEL_API_SECRET', '')


def _save_draft(gw: int, run_type: str, tweet_content: dict) -> int:
    """Insert a pending tweet draft and return its DB id."""
    import json as _json
    from services.db import execute_write, execute
    execute_write(
        """
        INSERT INTO tweet_drafts (gameweek, run_type, status, content)
        VALUES (%s, %s, 'pending', %s::jsonb)
        """,
        (gw, run_type, _json.dumps(tweet_content)),
    )
    rows = execute(
        "SELECT id FROM tweet_drafts WHERE gameweek=%s AND run_type=%s ORDER BY created_at DESC LIMIT 1",
        (gw, run_type),
    )
    return rows[0]['id']


def _notify_and_schedule(draft_id: int, tweet_content: dict, gw: int, run_type: str) -> None:
    """Send Telegram notification (fire-and-forget; scheduling is handled by remote agents)."""
    try:
        from intel.telegram_client import send_draft_notification
        msg_id = send_draft_notification(draft_id, tweet_content, gw, run_type)
        if msg_id:
            from services.db import execute_write
            execute_write(
                "UPDATE tweet_drafts SET telegram_message_id = %s WHERE id = %s",
                (msg_id, draft_id),
            )
    except Exception:
        logger.exception('Telegram notification failed for draft %d', draft_id)

    # Preview the branded card alongside the text so the reviewer sees exactly
    # what will post. Best-effort: a render/send failure must not block approval.
    card = (tweet_content or {}).get('card')
    if card:
        try:
            from services.share_cards import build_svg, render_png
            from intel.telegram_client import send_photo
            png = render_png(build_svg(card['type'], card['payload']))
            singles = tweet_content.get('single_tweets') or []
            caption = (singles[0] if singles else f'GW{gw} {run_type}-GW card')
            send_photo(png, caption)
        except Exception:
            logger.exception('Card preview failed for draft %d', draft_id)


def _check_bearer() -> bool:
    auth = request.headers.get('Authorization', '')
    if not auth.startswith('Bearer '):
        return False
    token = auth[len('Bearer '):]
    return bool(_INTEL_SECRET) and hmac.compare_digest(token, _INTEL_SECRET)


@intel_api_bp.route('/api/intel/trigger', methods=['POST'])
def trigger():
    if not _check_bearer():
        return jsonify({'error': 'unauthorized'}), 401

    body = request.get_json(silent=True) or {}
    run_type = body.get('run_type')
    gw = body.get('gw')

    if run_type not in ('pre', 'post', 'audit'):
        return jsonify({'error': 'run_type must be "pre", "post" or "audit"'}), 400

    if run_type == 'audit':
        try:
            from intel.audit_thread import compose_audit_thread
            from services.season import get_current_season
            season = get_current_season()
            tweet_content = compose_audit_thread(season)
            if not tweet_content:
                return jsonify({'status': 'no_data', 'run_type': 'audit', 'season': season}), 200
            audit_gw = (tweet_content.get('card') or {}).get('payload', {}).get('last_gw') or 0
            draft_id = _save_draft(audit_gw, 'audit', tweet_content)
            _notify_and_schedule(draft_id, tweet_content, audit_gw, 'audit')
            return jsonify({'status': 'ok', 'run_type': 'audit', 'season': season,
                            'draft_id': draft_id}), 200
        except Exception as e:
            logger.exception('audit thread failed')
            return jsonify({'error': str(e)}), 500

    if gw is not None:
        try:
            gw = int(gw)
        except (TypeError, ValueError):
            return jsonify({'error': 'gw must be an integer'}), 400

    import os as _os
    DATA_DIR = 'data'

    if run_type == 'pre':
        snapshot_path = _os.path.join(DATA_DIR, f'gw{gw}_pregw.json') if gw else None
        if snapshot_path and _os.path.exists(snapshot_path):
            return jsonify({'status': 'already_exists', 'gw': gw, 'run_type': 'pre'}), 200

        try:
            from intel.pipeline import run_pre
            from intel.tweet_agent import generate_tweets
            from intel.cards import build_card_for_run
            actual_gw, gw_data = run_pre(gw_override=gw, quiet=True)
            tweet_content = generate_tweets('pre', gw_data)
            card = build_card_for_run('pre', gw_data)
            if card:
                tweet_content['card'] = card  # rendered to PNG at post time
            draft_id = _save_draft(actual_gw, 'pre', tweet_content)
            _notify_and_schedule(draft_id, tweet_content, actual_gw, 'pre')
            path = _os.path.join(DATA_DIR, f'gw{actual_gw}_pregw.json')
            return jsonify({'status': 'ok', 'gw': actual_gw, 'run_type': 'pre',
                            'snapshot_path': path, 'draft_id': draft_id}), 200
        except Exception as e:
            logger.exception('run_pre failed')
            return jsonify({'error': str(e)}), 500

    # run_type == 'post'
    if gw:
        pre_path = _os.path.join(DATA_DIR, f'gw{gw}_pregw.json')
        if not _os.path.exists(pre_path):
            return jsonify({'error': 'pre_gw_snapshot_missing'}), 400

        post_path = _os.path.join(DATA_DIR, f'gw{gw}_postgw.json')
        if _os.path.exists(post_path):
            return jsonify({'status': 'already_exists', 'gw': gw, 'run_type': 'post'}), 200

    try:
        from intel.pipeline import run_post
        from intel.cards import build_card_for_run
        actual_gw, _, post_data = run_post(gw_override=gw, quiet=True)
        tweet_content = post_data.get('tweet_content') or {}
        card = build_card_for_run('post', post_data)
        if card:
            tweet_content['card'] = card  # recap card, rendered to PNG at post time
        draft_id = _save_draft(actual_gw, 'post', tweet_content)
        _notify_and_schedule(draft_id, tweet_content, actual_gw, 'post')
        path = _os.path.join(DATA_DIR, f'gw{actual_gw}_postgw.json')
        return jsonify({'status': 'ok', 'gw': actual_gw, 'run_type': 'post',
                        'snapshot_path': path, 'draft_id': draft_id}), 200
    except Exception as e:
        logger.exception('run_post failed')
        return jsonify({'error': str(e)}), 500
