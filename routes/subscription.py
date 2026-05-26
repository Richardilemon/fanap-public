"""
Subscription & Payment Routes
Handles pricing page, LemonSqueezy / crypto checkout, webhooks, and subscription management.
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
    get_subscription_service, PLAN_PRICES, EARLY_ADOPTER_LIMIT, PREMIUM_PLANS
)
from services.lemonsqueezy_service import get_lemonsqueezy_service
from services.crypto_service import get_crypto_service, SUPPORTED_CURRENCIES

logger = logging.getLogger(__name__)

subscription_bp = Blueprint('subscription', __name__)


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
    ls_svc = get_lemonsqueezy_service()

    return render_template(
        'pricing.html',
        trial_days_remaining=trial_days_remaining,
        user_subscription=user_subscription,
        slots_remaining=slots_remaining,
        slots_taken=slots_taken,
        early_adopter_limit=EARLY_ADOPTER_LIMIT,
        has_crypto=crypto_svc.is_configured,
        has_lemonsqueezy=ls_svc.is_configured,
        plan_prices=PLAN_PRICES,
        supported_cryptos=SUPPORTED_CURRENCIES,
    )


# =========================================================================
# LEMONSQUEEZY CHECKOUT
# =========================================================================
@subscription_bp.route('/subscribe/lemonsqueezy', methods=['POST'])
def subscribe_lemonsqueezy():
    """Generate a LemonSqueezy hosted checkout URL."""
    ls = get_lemonsqueezy_service()
    if not ls.is_configured:
        return jsonify({'error': 'Card payments are not available'}), 503

    data = request.get_json() or {}
    email = data.get('email', '').strip()
    plan = data.get('plan', 'premium_early')
    billing_cycle = data.get('billing_cycle', 'monthly')

    if not email:
        return jsonify({'error': 'Email is required'}), 400

    session['user_email'] = email

    if plan == 'gw_pass':
        billing_cycle = 'once'

    # Downgrade early plan if slots are gone
    if plan == 'premium_early':
        sub_svc = get_subscription_service()
        if sub_svc.get_early_adopter_slots_remaining() <= 0:
            plan = 'premium_regular'

    variant_id = ls.get_variant_id(plan, billing_cycle)
    if not variant_id:
        logger.error(f"No LS variant configured for plan={plan} billing={billing_cycle}")
        return jsonify({'error': 'Payment configuration error'}), 500

    user_id = session.get('user_id')
    checkout_url = ls.create_checkout(
        email=email,
        variant_id=variant_id,
        custom_data={
            'plan': plan,
            'billing_cycle': billing_cycle,
            'user_id': str(user_id) if user_id else '',
            'fpl_team_id': str(session.get('fpl_team_id', '')),
        },
        redirect_url=url_for('dashboard', _external=True),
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
    if plan == 'gw_pass':
        amount_cents = PLAN_PRICES['gw_pass']['once']
        billing_cycle = 'once'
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
        sub_id = sub_svc.activate_gw_pass(user_id, 'crypto_nowpayments')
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
@subscription_bp.route('/webhooks/lemonsqueezy', methods=['POST'])
def lemonsqueezy_webhook():
    """Handle LemonSqueezy webhook events."""
    ls = get_lemonsqueezy_service()
    signature = request.headers.get('X-Signature', '')
    payload = request.get_data()

    if not ls.verify_webhook_signature(payload, signature):
        abort(400)

    try:
        event = json.loads(payload)
    except json.JSONDecodeError:
        abort(400)

    event_name = event.get('meta', {}).get('event_name', '')
    custom_data = event.get('meta', {}).get('custom_data') or {}
    data = event.get('data', {})
    attrs = data.get('attributes', {})

    if event_name == 'subscription_created':
        _handle_ls_subscription_created(attrs, custom_data, data.get('id', ''))
    elif event_name == 'order_created':
        _handle_ls_order_created(attrs, custom_data, data.get('id', ''))
    elif event_name == 'subscription_cancelled':
        _handle_ls_subscription_cancelled(data.get('id', ''))

    return '', 200


def _resolve_user(email: str, custom_data: dict) -> Optional[int]:
    """Get or create a user from webhook custom_data / email."""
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
        logger.error(f"LS webhook: error resolving user for {email}: {e}")
        return None


def _handle_ls_subscription_created(attrs: dict, custom_data: dict, ls_sub_id: str):
    """Activate a recurring subscription on subscription_created."""
    sub_svc = get_subscription_service()

    # Idempotency: skip if already recorded
    if ls_sub_id and sub_svc.get_payment_by_reference(ls_sub_id):
        logger.info(f"LS subscription {ls_sub_id} already processed; skipping")
        return

    email = attrs.get('user_email', '')
    plan = custom_data.get('plan', 'premium_regular')
    billing_cycle = custom_data.get('billing_cycle', 'monthly')
    amount_cents = int(attrs.get('total', 0) or 0)
    currency = attrs.get('currency', 'USD').upper()

    user_id = _resolve_user(email, custom_data)
    if not user_id:
        logger.error(f"LS subscription_created: could not resolve user for {email}")
        return

    sub_id = sub_svc.create_subscription(
        user_id=user_id,
        plan=plan,
        payment_provider='lemonsqueezy',
        billing_cycle=billing_cycle,
        paystack_subscription_code=ls_sub_id,  # repurposed for LS subscription ID
    )

    sub_svc.record_payment(
        user_id=user_id,
        amount_cents=amount_cents,
        currency=currency,
        provider='lemonsqueezy',
        provider_reference=ls_sub_id,
        provider_data=attrs,
        subscription_id=sub_id,
        status='success',
    )


def _handle_ls_order_created(attrs: dict, custom_data: dict, ls_order_id: str):
    """Activate a GW Pass on order_created."""
    sub_svc = get_subscription_service()

    plan = custom_data.get('plan', '')
    if plan != 'gw_pass':
        return

    # Idempotency
    if ls_order_id and sub_svc.get_payment_by_reference(ls_order_id):
        logger.info(f"LS order {ls_order_id} already processed; skipping")
        return

    email = attrs.get('user_email', '')
    amount_cents = int(attrs.get('total', 0) or 0)
    currency = attrs.get('currency', 'USD').upper()

    user_id = _resolve_user(email, custom_data)
    if not user_id:
        logger.error(f"LS order_created: could not resolve user for {email}")
        return

    sub_id = sub_svc.activate_gw_pass(user_id, 'lemonsqueezy')

    sub_svc.record_payment(
        user_id=user_id,
        amount_cents=amount_cents,
        currency=currency,
        provider='lemonsqueezy',
        provider_reference=ls_order_id,
        provider_data=attrs,
        subscription_id=sub_id,
        status='success',
    )


def _handle_ls_subscription_cancelled(ls_sub_id: str):
    """Cancel subscription on subscription_cancelled."""
    if not ls_sub_id:
        return
    sub_svc = get_subscription_service()
    rows = sub_svc.execute_query(
        "SELECT id FROM subscriptions "
        "WHERE paystack_subscription_code = %s AND status = 'active'",
        (ls_sub_id,)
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

    return render_template('pricing.html',
        manage_mode=True,
        user_subscription=sub,
        slots_remaining=sub_svc.get_early_adopter_slots_remaining(),
        slots_taken=EARLY_ADOPTER_LIMIT - sub_svc.get_early_adopter_slots_remaining(),
        early_adopter_limit=EARLY_ADOPTER_LIMIT,
        has_lemonsqueezy=get_lemonsqueezy_service().is_configured,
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
