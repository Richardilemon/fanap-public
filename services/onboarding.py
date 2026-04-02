"""
Onboarding service — manages experience level and onboarding progress.
Stores data in users.settings JSONB (DB) and Flask session (fallback).
"""
import json
import logging
import os

import psycopg2

logger = logging.getLogger(__name__)

VALID_LEVELS = {"beginner", "intermediate", "advanced"}
DEFAULT_LEVEL = "intermediate"


class OnboardingService:
    def __init__(self):
        self.database_url = os.getenv("DATABASE_URL")

    def _get_connection(self):
        return psycopg2.connect(self.database_url, sslmode="require")

    def _load_settings(self, user_id: int) -> dict:
        """Load settings JSONB from DB for a user."""
        if not user_id or not self.database_url:
            return {}
        try:
            conn = self._get_connection()
            try:
                cur = conn.cursor()
                cur.execute("SELECT settings FROM users WHERE id = %s", (user_id,))
                row = cur.fetchone()
                if row and row[0]:
                    return row[0] if isinstance(row[0], dict) else json.loads(row[0])
                return {}
            finally:
                conn.close()
        except Exception as e:
            logger.warning(f"OnboardingService._load_settings error: {e}")
            return {}

    def _patch_settings(self, user_id: int, patch: dict):
        """Merge patch dict into users.settings JSONB."""
        if not user_id or not self.database_url:
            return
        try:
            conn = self._get_connection()
            try:
                cur = conn.cursor()
                cur.execute(
                    "UPDATE users SET settings = COALESCE(settings, '{}'::jsonb) || %s::jsonb WHERE id = %s",
                    (json.dumps(patch), user_id),
                )
                conn.commit()
            finally:
                conn.close()
        except Exception as e:
            logger.warning(f"OnboardingService._patch_settings error: {e}")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get_experience_level(self, user_id, session) -> str:
        """Return experience level; DB wins over session, default = intermediate."""
        if user_id:
            settings = self._load_settings(user_id)
            level = settings.get("experience_level")
            if level in VALID_LEVELS:
                return level
        level = session.get("experience_level")
        if level in VALID_LEVELS:
            return level
        return DEFAULT_LEVEL

    def set_experience_level(self, user_id, session, level: str):
        """Persist experience level to DB (if user) and session."""
        if level not in VALID_LEVELS:
            level = DEFAULT_LEVEL
        session["experience_level"] = level
        try:
            session.modified = True
        except AttributeError:
            pass
        if user_id:
            self._patch_settings(user_id, {"experience_level": level})

    def get_onboarding_progress(self, user_id, session) -> dict:
        """
        Returns dict with keys:
          - steps_completed: list[int]
          - skipped: bool
          - all_done: bool (all 4 steps complete or skipped)
        """
        if user_id:
            settings = self._load_settings(user_id)
        else:
            settings = {}

        steps = settings.get(
            "onboarding_steps_completed",
            session.get("onboarding_steps_completed", []),
        )
        skipped = settings.get(
            "onboarding_skipped",
            session.get("onboarding_skipped", False),
        )
        all_done = skipped or len(steps) >= 4
        return {"steps_completed": steps, "skipped": skipped, "all_done": all_done}

    def mark_step_complete(self, user_id, session, step: int):
        """Accumulate completed step in DB and session."""
        progress = self.get_onboarding_progress(user_id, session)
        steps = list(set(progress["steps_completed"] + [step]))
        session["onboarding_steps_completed"] = steps
        try:
            session.modified = True
        except AttributeError:
            pass
        if user_id:
            self._patch_settings(user_id, {"onboarding_steps_completed": steps})

    def skip_onboarding(self, user_id, session, step=None):
        """Mark onboarding as skipped, recording which step they were on."""
        session["onboarding_skipped"] = True
        try:
            session.modified = True
        except AttributeError:
            pass
        patch = {"onboarding_skipped": True}
        if step is not None:
            patch["onboarding_skipped_at_step"] = step
        if user_id:
            self._patch_settings(user_id, patch)

    def log_event(self, user_id, event_type: str, step=None):
        """
        Write an onboarding funnel event to onboarding_events.
        Silently swallows errors — analytics must never break the flow.
        No-ops for unauthenticated users (user_id is None).
        """
        if not user_id or not self.database_url:
            return
        try:
            conn = self._get_connection()
            try:
                cur = conn.cursor()
                cur.execute(
                    "INSERT INTO onboarding_events (user_id, event_type, step) VALUES (%s, %s, %s)",
                    (user_id, event_type, step),
                )
                conn.commit()
            finally:
                conn.close()
        except Exception as e:
            logger.warning(f"OnboardingService.log_event error: {e}")

    def needs_onboarding_redirect(self, user_id, session):
        """
        Call after login. Returns:
          - '/onboard/level'  if no level set yet
          - '/onboard'        if beginner has never started the tour
          - 'resume'          if beginner is mid-tour (started but not finished)
          - None              proceed normally
        """
        level = self.get_experience_level(user_id, session)
        if not session.get("experience_level") and not (
            user_id and self._load_settings(user_id).get("experience_level")
        ):
            return "/onboard/level"
        if level == "beginner":
            progress = self.get_onboarding_progress(user_id, session)
            if not progress["all_done"]:
                if progress["steps_completed"]:
                    return "resume"
                return "/onboard"
        return None


_service = None


def get_onboarding_service() -> OnboardingService:
    global _service
    if _service is None:
        _service = OnboardingService()
    return _service
