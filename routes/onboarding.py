"""
Onboarding routes — experience level selection and guided onboarding flow.
"""
import logging
from flask import Blueprint, render_template, request, session, redirect, url_for, jsonify

from services.learning_content import ONBOARDING_STEPS
from services.onboarding import get_onboarding_service

logger = logging.getLogger(__name__)
onboarding_bp = Blueprint("onboarding", __name__)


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
    for i in range(1, 8):
        if i not in completed:
            current_step = i
            break
    else:
        current_step = 7  # all done — show final step

    step_data = next((s for s in ONBOARDING_STEPS if s["step"] == current_step), ONBOARDING_STEPS[0])

    return render_template(
        "onboard.html",
        steps=ONBOARDING_STEPS,
        current_step=current_step,
        step_data=step_data,
        completed=completed,
        all_done=progress["all_done"],
    )


@onboarding_bp.route("/onboard/step", methods=["POST"])
def complete_step():
    """Mark a step complete; return next step number."""
    data = request.get_json(silent=True) or {}
    step = int(data.get("step", 1))
    svc = get_onboarding_service()
    svc.mark_step_complete(_user_id(), session, step)
    next_step = step + 1 if step < 7 else 7
    return jsonify({"next_step": next_step, "all_done": next_step > 7})


@onboarding_bp.route("/onboard/skip", methods=["POST"])
def skip_onboarding():
    """Skip onboarding entirely."""
    svc = get_onboarding_service()
    svc.skip_onboarding(_user_id(), session)
    return redirect(url_for("dashboard"))
