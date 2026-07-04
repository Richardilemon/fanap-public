"""
Subscription & Payment Routes
Handles pricing page, Polar / crypto checkout, webhooks, and subscription management.
"""
import uuid
import json
import logging
from typing import Optional
from flask import (
    Blueprint, render_template, request, jsonify, session,
    redirect, url_for, flash, abort
)

from services.subscription_service import (
    get_subscription_service, PLAN_PRICES, EARLY_ADOPTER_LIMIT, PREMIUM_PLANS,
    _fetch_bootstrap,
)
from services.gw_pass import get_upcoming_gw_options, resolve_pass_gw
from services.polar_service import get_polar_service
from services.crypto_service import get_crypto_service, SUPPORTED_CURRENCIES

logger = logging.getLogger(__name__)

subscription_bp = Blueprint('subscription', __name__)


def _resolve_requested_gw(raw_gw) -> Optional[int]:
    """Validate a requested GW-pass gameweek against upcoming deadlines.

    Returns the bound gameweek (requested if valid, else the next upcoming),
    or None when nothing is purchasable (off-season / no fixtures yet).
    """
    requested = None
    try:
        if raw_gw is not None:
            requested = int(raw_gw)
    except (TypeError, ValueError):
        requested = None
    try:
        return resolve_pass_gw(_fetch_bootstrap(), requested)
    except Exception:
        logger.exception("GW pass gameweek resolution failed")
        return None


# =========================================================================
# PRICING PAGE
# =========================================================================
@subscription_bp.route('/pricing')
def pricing():
    """Pricing page."""
    user_id = session.get('user_id')
    trial_days_remaining = None
    user_subscription = None
    slots_remaining = 0

    try:
        sub_svc = get_subscription_service()
        slots_remaining = sub_svc.get_early_adopter_slots_remaining()
        if user_id:
            user_subscription = sub_svc.get_user_subscription(user_id)
            if user_subscription and user_subscription.get('plan') == 'free_trial':
                trial_days_remaining = sub_svc.get_trial_days_remaining(user_id)
    except Exception as e:
        logger.error(f"Error loading pricing context: {e}")

    slots_taken = max(0, EARLY_ADOPTER_LIMIT - slots_remaining)
    crypto_svc = get_crypto_service()
    polar_svc = get_polar_service()

    # GW pass picker: upcoming deadlines, empty during the off-season gap
    # (the card renders disabled then).
    gw_pass_options = []
    try:
        gw_pass_options = get_upcoming_gw_options(_fetch_bootstrap())
    except Exception:
        logger.warning("GW pass options unavailable for pricing page", exc_info=True)

    return render_template(
        'pricing.html',
        trial_days_remaining=trial_days_remaining,
        user_subscription=user_subscription,
        slots_remaining=slots_remaining,
        slots_taken=slots_taken,
        early_adopter_limit=EARLY_ADOPTER_LIMIT,
        has_crypto=crypto_svc.is_configured,
        has_polar=polar_svc.is_configured,
        plan_prices=PLAN_PRICES,
        supported_cryptos=SUPPORTED_CURRENCIES,
        gw_pass_options=gw_pass_options,
        gw_pass_available=bool(gw_pass_options),
    )


# =========================================================================
# POLAR CHECKOUT
# =========================================================================
@subscription_bp.route('/subscribe/polar', methods=['POST'])
def subscribe_polar():
    """Generate a Polar.sh hosted checkout URL."""
    polar = get_polar_service()
    if not polar.is_configured:
        return jsonify({'error': 'Card payments are not available'}), 503

    data = request.get_json() or {}
    email = data.get('email', '').strip()
    plan = data.get('plan', 'premium_early')
    billing_cycle = data.get('billing_cycle', 'monthly')

    if not email:
        return jsonify({'error': 'Email is required'}), 400

    session['user_email'] = email

    gw_pass_gw = None
    if plan == 'gw_pass':
        billing_cycle = 'once'
        gw_pass_gw = _resolve_requested_gw(data.get('gw'))
        if gw_pass_gw is None:
            return jsonify({
                'error': 'GW Passes return when the new season fixtures are live.'
            }), 400

    # Downgrade early plan if slots are gone
    if plan == 'premium_early':
        sub_svc = get_subscription_service()
        if sub_svc.get_early_adopter_slots_remaining() <= 0:
            plan = 'premium_regular'

    product_id = polar.get_product_id(plan, billing_cycle)
    if not product_id:
        logger.error(f"No Polar product configured for plan={plan} billing={billing_cycle}")
        return jsonify({'error': 'Payment configuration error'}), 500

    user_id = session.get('user_id')
    fpl_team_id = session.get('fpl_team_id')

    # Polar rejects empty-string metadata values (min_length 1), so only
    # include user_id / fpl_team_id when we actually have them — a logged-out
    # visitor has neither, and sending '' would 422 the whole checkout.
    custom_data = {'plan': plan, 'billing_cycle': billing_cycle}
    if user_id:
        custom_data['user_id'] = str(user_id)
    if fpl_team_id:
        custom_data['fpl_team_id'] = str(fpl_team_id)
    if gw_pass_gw is not None:
        custom_data['gw'] = str(gw_pass_gw)

    checkout_url = polar.create_checkout(
        email=email,
        product_id=product_id,
        custom_data=custom_data,
        success_url=url_for('dashboard', _external=True),
    )

    if not checkout_url:
        return jsonify({'error': 'Failed to create checkout'}), 500

    return jsonify({'checkout_url': checkout_url})


# =========================================================================
# CRYPTO CHECKOUT
# =========================================================================
@subscription_bp.route('/subscribe/crypto', methods=['POST'])
def subscribe_crypto():
    """Create a crypto payment invoice via NOWPayments."""
    crypto = get_crypto_service()
    if not crypto.is_configured:
        return jsonify({'error': 'Crypto payments are not available'}), 503

    data = request.get_json() or {}
    email = data.get('email', '').strip()
    plan = data.get('plan', 'premium_early')
    billing_cycle = data.get('billing_cycle', 'monthly')
    crypto_currency = data.get('crypto_currency', 'usdttrc20')

    if not email:
        return jsonify({'error': 'Email is required'}), 400
    if crypto_currency not in SUPPORTED_CURRENCIES:
        return jsonify({'error': 'Unsupported cryptocurrency'}), 400

    session['user_email'] = email

    # Determine amount in USD
    prices = PLAN_PRICES.get(plan, PLAN_PRICES['premium_regular'])
    gw_pass_gw = None
    if plan == 'gw_pass':
        amount_cents = PLAN_PRICES['gw_pass']['once']
        billing_cycle = 'once'
        gw_pass_gw = _resolve_requested_gw(data.get('gw'))
        if gw_pass_gw is None:
            return jsonify({
                'error': 'GW Passes return when the new season fixtures are live.'
            }), 400
    else:
        amount_cents = prices.get(billing_cycle, prices.get('monthly', 300))

    # Check early adopter
    if plan == 'premium_early':
        sub_svc = get_subscription_service()
        if sub_svc.get_early_adopter_slots_remaining() <= 0:
            plan = 'premium_regular'
            amount_cents = PLAN_PRICES['premium_regular'].get(billing_cycle, 300)

    amount_usd = amount_cents / 100
    order_id = f"fanap_{plan}_{uuid.uuid4().hex[:12]}"

    result = crypto.create_payment(
        amount_usd=amount_usd,
        order_id=order_id,
        crypto_currency=crypto_currency,
        description=f"Fanap {plan.replace('_', ' ').title()} ({billing_cycle})"
    )

    if not result:
        return jsonify({'error': 'Failed to create crypto payment'}), 500

    # Store pending info
    session['pending_crypto'] = {
        'order_id': order_id,
        'payment_id': str(result.get('payment_id')),
        'plan': plan,
        'billing_cycle': billing_cycle,
        'amount_cents': amount_cents,
        'email': email,
        'gw': gw_pass_gw,
    }

    return jsonify({
        'payment_id': result.get('payment_id'),
        'pay_address': result.get('pay_address'),
        'pay_amount': result.get('pay_amount'),
        'pay_currency': result.get('pay_currency'),
        'order_id': order_id,
    })


@subscription_bp.route('/subscribe/crypto/pay')
def crypto_pay():
    """Render crypto payment page with address and countdown."""
    payment_id = request.args.get('payment_id', '')
    pay_address = request.args.get('address', '')
    pay_amount = request.args.get('amount', '')
    pay_currency = request.args.get('currency', '')

    if not payment_id or not pay_address:
        flash('Invalid payment details', 'error')
        return redirect(url_for('subscription.pricing'))

    return render_template(
        'crypto_payment.html',
        payment_id=payment_id,
        pay_address=pay_address,
        pay_amount=pay_amount,
        pay_currency=pay_currency,
        active_page='pricing',
    )


@subscription_bp.route('/subscribe/crypto/status/<payment_id>')
def crypto_status(payment_id):
    """Poll crypto payment status (AJAX)."""
    crypto = get_crypto_service()
    if not crypto.is_configured:
        return jsonify({'status': 'error', 'message': 'Not configured'}), 503

    result = crypto.get_payment_status(payment_id)
    if not result:
        return jsonify({'status': 'waiting'})

    payment_status = result.get('payment_status', 'waiting')

    # If confirmed/finished, activate subscription
    if payment_status in ('confirmed', 'finished'):
        pending = session.get('pending_crypto', {})
        if pending and not session.get('crypto_activated'):
            _activate_crypto_subscription(pending, result)
            session['crypto_activated'] = True

    return jsonify({
        'status': payment_status,
        'actually_paid': result.get('actually_paid'),
    })


def _activate_crypto_subscription(pending: dict, crypto_result: dict):
    """Activate subscription after confirmed crypto payment.

    Defense-in-depth against underpayment and replay:
    - Verifies actually_paid >= pay_amount (crypto-level underpayment check).
    - Verifies NOWPayments-reported price_amount >= intended plan price
      (fiat-level check that the invoice wasn't re-priced).
    - Idempotent via provider_reference (payment_id) lookup.
    """
    sub_svc = get_subscription_service()
    email = pending.get('email', '')
    plan = pending.get('plan', 'premium_regular')
    billing_cycle = pending.get('billing_cycle', 'monthly')
    payment_id_str = str(crypto_result.get('payment_id', '') or '')

    # ---- Idempotency guard ----
    if payment_id_str:
        existing = sub_svc.get_payment_by_reference(payment_id_str)
        if existing and existing.get('status') == 'success':
            logger.info(
                f"Crypto payment {payment_id_str} already processed; skipping activation"
            )
            return

    # ---- Crypto-level underpayment check ----
    try:
        actually_paid = float(crypto_result.get('actually_paid') or 0)
        pay_amount = float(crypto_result.get('pay_amount') or 0)
    except (TypeError, ValueError):
        logger.error(f"Invalid crypto amount fields in {payment_id_str}: {crypto_result}")
        return

    # 0.5% tolerance for fee/rounding dust. pay_amount must be > 0 to mean anything.
    if pay_amount <= 0 or actually_paid < pay_amount * 0.995:
        logger.warning(
            f"Crypto underpayment: payment_id={payment_id_str}, "
            f"paid={actually_paid}, expected={pay_amount}"
        )
        return

    # ---- Fiat-level verification ----
    expected_cents = int(pending.get('amount_cents') or 0)
    try:
        fiat_paid_cents = int(round(float(crypto_result.get('price_amount') or 0) * 100))
    except (TypeError, ValueError):
        logger.error(f"Invalid price_amount in {payment_id_str}: {crypto_result}")
        return

    if expected_cents <= 0 or fiat_paid_cents < expected_cents:
        logger.error(
            f"Crypto fiat mismatch: payment_id={payment_id_str}, "
            f"paid_cents={fiat_paid_cents}, expected={expected_cents}"
        )
        return

    user_id = session.get('user_id')
    if not user_id:
        from services.manager_dna import get_dna_service
        try:
            dna = get_dna_service()
            user_id = dna.create_or_get_user(email, session.get('fpl_team_id'))
            session['user_id'] = user_id
            session['user_email'] = email
        except Exception as e:
            logger.error(f"Error creating user for crypto payment: {e}")
            return

    if plan == 'gw_pass':
        sub_id = sub_svc.activate_gw_pass(
            user_id, 'crypto_nowpayments', gameweek=pending.get('gw'))
    else:
        sub_id = sub_svc.create_subscription(
            user_id=user_id,
            plan=plan,
            payment_provider='crypto_nowpayments',
            billing_cycle=billing_cycle,
        )

    sub_svc.record_payment(
        user_id=user_id,
        amount_cents=fiat_paid_cents,
        currency='USD',
        provider='crypto_nowpayments',
        provider_reference=payment_id_str,
        provider_data=crypto_result,
        subscription_id=sub_id,
        crypto_currency=crypto_result.get('pay_currency'),
        crypto_amount=str(crypto_result.get('actually_paid', '')),
        crypto_address=crypto_result.get('pay_address'),
        status='success',
    )


# =========================================================================
# WEBHOOKS
# =========================================================================
@subscription_bp.route('/webhooks/polar', methods=['POST'])
def polar_webhook():
    """Handle Polar.sh webhook events (Standard Webhooks signed)."""
    polar = get_polar_service()
    payload = request.get_data()

    if not polar.verify_webhook_signature(payload, request.headers):
        abort(400)

    try:
        event = json.loads(payload)
    except json.JSONDecodeError:
        logger.warning("Polar webhook: signature valid but body is not JSON", exc_info=True)
        abort(400)

    event_type = event.get('type', '')
    data = event.get('data') or {}

    if event_type == 'subscription.created':
        _handle_polar_subscription_created(data)
    elif event_type == 'order.created':
        _handle_polar_order_created(data, polar)
    elif event_type == 'subscription.canceled':
        _handle_polar_subscription_canceled(data.get('id', ''))

    return '', 200


def _resolve_user(email: str, custom_data: dict) -> Optional[int]:
    """Get or create a user from webhook metadata / email."""
    from services.manager_dna import get_dna_service
    user_id = custom_data.get('user_id')
    if user_id:
        try:
            return int(user_id)
        except (TypeError, ValueError):
            pass
    try:
        dna = get_dna_service()
        fpl_team_id = custom_data.get('fpl_team_id') or None
        if fpl_team_id:
            try:
                fpl_team_id = int(fpl_team_id)
            except (TypeError, ValueError):
                fpl_team_id = None
        return dna.create_or_get_user(email, fpl_team_id)
    except Exception as e:
        logger.error(f"Polar webhook: error resolving user for {email}: {e}")
        return None


def _handle_polar_subscription_created(data: dict):
    """Activate a recurring subscription on subscription.created."""
    sub_svc = get_subscription_service()
    polar_sub_id = data.get('id', '')

    # Idempotency: skip if already recorded
    if polar_sub_id and sub_svc.get_payment_by_reference(polar_sub_id):
        logger.info(f"Polar subscription {polar_sub_id} already processed; skipping")
        return

    metadata = data.get('metadata') or {}
    email = (data.get('customer') or {}).get('email') or data.get('customer_email', '')
    plan = metadata.get('plan', 'premium_regular')
    billing_cycle = metadata.get('billing_cycle', 'monthly')
    amount_cents = int(data.get('amount', 0) or 0)
    currency = (data.get('currency') or 'USD').upper()

    user_id = _resolve_user(email, metadata)
    if not user_id:
        logger.error(f"Polar subscription.created: could not resolve user for {email}")
        return

    sub_id = sub_svc.create_subscription(
        user_id=user_id,
        plan=plan,
        payment_provider='polar',
        billing_cycle=billing_cycle,
        paystack_subscription_code=polar_sub_id,  # column repurposed for Polar subscription ID
    )

    sub_svc.record_payment(
        user_id=user_id,
        amount_cents=amount_cents,
        currency=currency,
        provider='polar',
        provider_reference=polar_sub_id,
        provider_data=data,
        subscription_id=sub_id,
        status='success',
    )


def _handle_polar_order_created(data: dict, polar):
    """Activate a GW Pass on order.created (one-time orders only)."""
    sub_svc = get_subscription_service()
    polar_order_id = data.get('id', '')

    # Filter to GW Pass product only — other orders are the initial charge for
    # a recurring subscription and will be handled via subscription.created.
    gw_pass_product_id = polar.get_product_id('gw_pass', 'once')
    if data.get('product_id') != gw_pass_product_id:
        return

    # Idempotency
    if polar_order_id and sub_svc.get_payment_by_reference(polar_order_id):
        logger.info(f"Polar order {polar_order_id} already processed; skipping")
        return

    metadata = data.get('metadata') or {}
    email = (data.get('customer') or {}).get('email') or data.get('customer_email', '')
    amount_cents = int(data.get('amount', 0) or 0)
    currency = (data.get('currency') or 'USD').upper()

    user_id = _resolve_user(email, metadata)
    if not user_id:
        logger.error(f"Polar order.created: could not resolve user for {email}")
        return

    gw = None
    try:
        if metadata.get('gw') is not None:
            gw = int(metadata['gw'])
    except (TypeError, ValueError):
        gw = None

    sub_id = sub_svc.activate_gw_pass(user_id, 'polar', gameweek=gw)

    sub_svc.record_payment(
        user_id=user_id,
        amount_cents=amount_cents,
        currency=currency,
        provider='polar',
        provider_reference=polar_order_id,
        provider_data=data,
        subscription_id=sub_id,
        status='success',
    )


def _handle_polar_subscription_canceled(polar_sub_id: str):
    """Cancel subscription on subscription.canceled."""
    if not polar_sub_id:
        return
    sub_svc = get_subscription_service()
    rows = sub_svc.execute_query(
        "SELECT id FROM subscriptions "
        "WHERE paystack_subscription_code = %s AND status = 'active'",
        (polar_sub_id,)
    )
    if rows:
        sub_svc.cancel_subscription(rows[0]['id'])


@subscription_bp.route('/webhooks/nowpayments', methods=['POST'])
def nowpayments_webhook():
    """Handle NOWPayments IPN callback."""
    crypto = get_crypto_service()
    signature = request.headers.get('x-nowpayments-sig', '')
    payload = request.get_data()

    if not crypto.verify_ipn_signature(payload, signature):
        abort(400)

    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        logger.warning("NOWPayments IPN: signature valid but body is not JSON", exc_info=True)
        abort(400)

    payment_status = data.get('payment_status')
    payment_id = str(data.get('payment_id', ''))

    if payment_status in ('confirmed', 'finished') and payment_id:
        sub_svc = get_subscription_service()
        payment = sub_svc.get_payment_by_reference(payment_id)
        if payment:
            sub_svc.update_payment_status(payment['id'], 'success', data)

    return '', 200


# =========================================================================
# SUBSCRIPTION MANAGEMENT
# =========================================================================
@subscription_bp.route('/subscription/manage')
def manage_subscription():
    """Manage subscription page."""
    user_id = session.get('user_id')
    if not user_id:
        return redirect(url_for('subscription.pricing'))

    sub_svc = get_subscription_service()
    sub = sub_svc.get_user_subscription(user_id)

    if not sub:
        return redirect(url_for('subscription.pricing'))

    try:
        gw_pass_options = get_upcoming_gw_options(_fetch_bootstrap())
    except Exception:
        gw_pass_options = []

    return render_template('pricing.html',
        manage_mode=True,
        gw_pass_options=gw_pass_options,
        gw_pass_available=bool(gw_pass_options),
        user_subscription=sub,
        slots_remaining=sub_svc.get_early_adopter_slots_remaining(),
        slots_taken=EARLY_ADOPTER_LIMIT - sub_svc.get_early_adopter_slots_remaining(),
        early_adopter_limit=EARLY_ADOPTER_LIMIT,
        has_polar=get_polar_service().is_configured,
        has_crypto=get_crypto_service().is_configured,
        supported_cryptos=SUPPORTED_CURRENCIES,
        user_email=session.get('user_email', ''),
    )


@subscription_bp.route('/subscription/cancel', methods=['POST'])
def cancel_subscription():
    """Cancel the current subscription."""
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({'error': 'Not logged in'}), 401

    sub_svc = get_subscription_service()
    sub = sub_svc.get_user_subscription(user_id)

    if not sub:
        return jsonify({'error': 'No active subscription'}), 404

    sub_svc.cancel_subscription(sub['id'])
    return jsonify({'status': 'cancelled', 'message': 'Subscription cancelled. You retain access until the end of your billing period.'})
