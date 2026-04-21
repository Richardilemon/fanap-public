"""
Subscription & Payment Routes
Handles pricing page, Paystack / crypto checkout, webhooks, and subscription management.
"""
import uuid
import json
import logging
from flask import (
    Blueprint, render_template, request, jsonify, session,
    redirect, url_for, flash, abort
)

from services.subscription_service import (
    get_subscription_service, PLAN_PRICES, EARLY_ADOPTER_LIMIT, PREMIUM_PLANS
)
from services.paystack_service import get_paystack_service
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

    return render_template(
        'pricing.html',
        trial_days_remaining=trial_days_remaining,
        user_subscription=user_subscription,
        slots_remaining=slots_remaining,
        slots_taken=slots_taken,
        early_adopter_limit=EARLY_ADOPTER_LIMIT,
        has_crypto=crypto_svc.is_configured,
        plan_prices=PLAN_PRICES,
        supported_cryptos=SUPPORTED_CURRENCIES,
    )


# =========================================================================
# PAYSTACK CHECKOUT
# =========================================================================
@subscription_bp.route('/subscribe/paystack', methods=['POST'])
def subscribe_paystack():
    """Initialize a Paystack payment transaction."""
    paystack = get_paystack_service()
    if not paystack.is_configured:
        return jsonify({'error': 'Paystack payments are not available'}), 503

    data = request.get_json() or {}
    email = data.get('email', '').strip()
    plan = data.get('plan', 'premium_early')
    billing_cycle = data.get('billing_cycle', 'monthly')

    if not email:
        return jsonify({'error': 'Email is required'}), 400

    # Store email in session
    session['user_email'] = email

    # Determine amount
    prices = PLAN_PRICES.get(plan, PLAN_PRICES['premium_regular'])
    amount_cents = prices.get(billing_cycle, prices.get('monthly', 300))
    if plan == 'gw_pass':
        billing_cycle = 'once'
        amount_cents = PLAN_PRICES['gw_pass']['once']

    # Check early adopter availability
    if plan == 'premium_early':
        sub_svc = get_subscription_service()
        if sub_svc.get_early_adopter_slots_remaining() <= 0:
            plan = 'premium_regular'
            amount_cents = PLAN_PRICES['premium_regular'].get(billing_cycle, 300)

    reference = f"fanap_{plan}_{uuid.uuid4().hex[:12]}"
    callback_url = url_for('subscription.paystack_callback', _external=True)

    result = paystack.initialize_transaction(
        email=email,
        amount_cents=amount_cents,
        reference=reference,
        callback_url=callback_url,
        metadata={
            'plan': plan,
            'billing_cycle': billing_cycle,
            'custom_fields': [
                {'display_name': 'Plan', 'variable_name': 'plan', 'value': plan},
            ]
        }
    )

    if not result:
        return jsonify({'error': 'Failed to initialize payment'}), 500

    # Store pending info in session
    session['pending_payment'] = {
        'reference': reference,
        'plan': plan,
        'billing_cycle': billing_cycle,
        'amount_cents': amount_cents,
        'email': email,
    }

    return jsonify({
        'authorization_url': result['authorization_url'],
        'reference': reference,
    })


@subscription_bp.route('/subscribe/paystack/callback')
def paystack_callback():
    """Handle Paystack redirect after payment."""
    reference = request.args.get('reference') or request.args.get('trxref')
    if not reference:
        flash('Payment reference missing', 'error')
        return redirect(url_for('subscription.pricing'))

    paystack = get_paystack_service()
    result = paystack.verify_transaction(reference)

    if not result or result.get('status') != 'success':
        flash('Payment verification failed. Please try again.', 'error')
        return redirect(url_for('subscription.pricing'))

    sub_svc = get_subscription_service()

    # Idempotency: if this reference was already processed, don't double-activate.
    existing_payment = sub_svc.get_payment_by_reference(reference)
    if existing_payment and existing_payment.get('status') == 'success':
        logger.info(f"Paystack reference {reference} already processed; skipping")
        flash('Payment already applied to your account.', 'info')
        return redirect(url_for('dashboard'))

    # Get pending payment info
    pending = session.pop('pending_payment', {})
    plan = pending.get('plan', 'premium_regular')
    billing_cycle = pending.get('billing_cycle', 'monthly')
    email = pending.get('email', result.get('customer', {}).get('email', ''))
    expected_cents = int(pending.get('amount_cents') or 0)

    # Verify Paystack reported amount matches the intended plan price. Paystack
    # echoes the amount we initialized — this guards against session tampering
    # and Paystack-side modification.
    try:
        actual_cents = int(result.get('amount', 0) or 0)
    except (TypeError, ValueError):
        actual_cents = 0

    if expected_cents <= 0 or actual_cents < expected_cents:
        logger.error(
            f"Paystack amount mismatch: reference={reference}, "
            f"expected={expected_cents}, got={actual_cents}"
        )
        flash(
            'Payment amount verification failed. '
            'Please contact support with your reference number.',
            'error'
        )
        return redirect(url_for('subscription.pricing'))

    # Ensure we have a user_id
    user_id = session.get('user_id')
    if not user_id:
        # Create user from email
        from services.manager_dna import get_dna_service
        try:
            dna = get_dna_service()
            fpl_team_id = session.get('fpl_team_id')
            user_id = dna.create_or_get_user(email, fpl_team_id)
            session['user_id'] = user_id
            session['user_email'] = email
        except Exception as e:
            logger.error(f"Error creating user for payment: {e}")
            flash('Payment succeeded but account setup failed. Contact support.', 'error')
            return redirect(url_for('subscription.pricing'))

    # Create subscription
    if plan == 'gw_pass':
        sub_id = sub_svc.activate_gw_pass(user_id, 'paystack')
    else:
        sub_id = sub_svc.create_subscription(
            user_id=user_id,
            plan=plan,
            payment_provider='paystack',
            billing_cycle=billing_cycle,
            paystack_customer_code=result.get('customer', {}).get('customer_code'),
        )

    # Record payment
    sub_svc.record_payment(
        user_id=user_id,
        amount_cents=actual_cents,
        currency=result.get('currency', 'USD'),
        provider='paystack',
        provider_reference=reference,
        provider_data=result,
        subscription_id=sub_id,
        status='success',
    )

    flash('Payment successful! Welcome to Fanap Premium.', 'success')
    return redirect(url_for('dashboard'))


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
@subscription_bp.route('/webhooks/paystack', methods=['POST'])
def paystack_webhook():
    """Handle Paystack webhook events."""
    paystack = get_paystack_service()
    signature = request.headers.get('x-paystack-signature', '')
    payload = request.get_data()

    if not paystack.verify_webhook_signature(payload, signature):
        abort(400)

    try:
        event = json.loads(payload)
    except json.JSONDecodeError:
        abort(400)

    event_type = event.get('event')
    data = event.get('data', {})

    if event_type == 'charge.success':
        reference = data.get('reference')
        if reference:
            sub_svc = get_subscription_service()
            payment = sub_svc.get_payment_by_reference(reference)
            if payment:
                sub_svc.update_payment_status(payment['id'], 'success', data)
    elif event_type == 'subscription.not_renew':
        sub_code = data.get('subscription_code')
        if sub_code:
            sub_svc = get_subscription_service()
            rows = sub_svc.execute_query(
                "SELECT id FROM subscriptions WHERE paystack_subscription_code = %s AND status = 'active'",
                (sub_code,)
            )
            if rows:
                sub_svc.cancel_subscription(rows[0]['id'])

    return '', 200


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
        has_paystack=get_paystack_service().is_configured,
        has_crypto=get_crypto_service().is_configured,
        paystack_public_key=get_paystack_service().public_key or '',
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
