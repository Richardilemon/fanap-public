"""
Onboarding routes — experience level selection and guided onboarding flow.
"""
import logging
from flask import Blueprint, render_template, request, session, redirect, url_for, jsonify

from services.learning_content import ONBOARDING_STEPS
from services.onboarding import get_onboarding_service

logger = logging.getLogger(__name__)
onboarding_bp = Blueprint("onboarding", __name__)

TOTAL_STEPS = len(ONBOARDING_STEPS)


def _user_id():
    return session.get("user_id")


@onboarding_bp.route("/onboard/level")
def level_select():
    """Let the user declare their FPL experience level."""
    return render_template("level_select.html")


@onboarding_bp.route("/onboard/set-level", methods=["POST"])
def set_level():
    """Save chosen level; beginners go to onboarding, others go to dashboard."""
    level = request.form.get("level", "intermediate")
    svc = get_onboarding_service()
    svc.set_experience_level(_user_id(), session, level)

    if level == "beginner":
        return redirect(url_for("onboarding.onboard"))
    return redirect(url_for("dashboard"))


@onboarding_bp.route("/onboard")
def onboard():
    """Step-by-step onboarding page for beginners."""
    svc = get_onboarding_service()
    progress = svc.get_onboarding_progress(_user_id(), session)
    completed = progress["steps_completed"]

    # Find the first incomplete step (1-indexed)
    current_step = 1
    for i in range(1, TOTAL_STEPS + 1):
        if i not in completed:
            current_step = i
            break
    else:
        current_step = TOTAL_STEPS  # all done — show final step

    step_data = next((s for s in ONBOARDING_STEPS if s["step"] == current_step), ONBOARDING_STEPS[0])

    return render_template(
        "onboard.html",
        steps=ONBOARDING_STEPS,
        current_step=current_step,
        step_data=step_data,
        completed=completed,
        all_done=progress["all_done"],
        total_steps=TOTAL_STEPS,
    )


@onboarding_bp.route("/onboard/step", methods=["POST"])
def complete_step():
    """Mark a step complete; return next step or redirect to complete page."""
    data = request.get_json(silent=True) or {}
    step = int(data.get("step", 1))
    svc = get_onboarding_service()
    svc.mark_step_complete(_user_id(), session, step)
    svc.log_event(_user_id(), "step_completed", step=step)

    next_step = step + 1 if step < TOTAL_STEPS else TOTAL_STEPS
    all_done = next_step > TOTAL_STEPS

    response = {"next_step": next_step, "all_done": all_done}
    if all_done:
        svc.log_event(_user_id(), "completed")
        response["redirect"] = "/onboard/complete"
    return jsonify(response)


@onboarding_bp.route("/onboard/skip", methods=["POST"])
def skip_onboarding():
    """Skip onboarding, recording which step the user was on."""
    current_step = request.form.get("current_step", type=int)
    svc = get_onboarding_service()
    svc.skip_onboarding(_user_id(), session, step=current_step)
    svc.log_event(_user_id(), "skipped", step=current_step)
    return redirect(url_for("onboarding.onboard_complete"))


@onboarding_bp.route("/onboard/complete")
def onboard_complete():
    """Post-onboarding landing page."""
    return render_template("onboard_complete.html")


@onboarding_bp.route("/onboard/event", methods=["POST"])
def onboarding_event():
    """Client-side step_viewed events."""
    data = request.get_json(silent=True) or {}
    event_type = data.get("event_type")
    step = data.get("step")
    if event_type not in {"step_viewed"}:
        return jsonify({"ok": False}), 400
    svc = get_onboarding_service()
    svc.log_event(_user_id(), event_type, step=step)
    return jsonify({"ok": True})
