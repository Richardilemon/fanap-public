"""
Tests for OnboardingService.
Uses mocked DB so no live connection required.
"""
import json
import pytest
from unittest.mock import MagicMock, patch, call

from services.onboarding import OnboardingService


@pytest.fixture
def svc():
    s = OnboardingService()
    s.database_url = "postgresql://mock"
    return s


@pytest.fixture
def empty_session():
    return {}


# --------------------------------------------------------------------------
# get_experience_level
# --------------------------------------------------------------------------

def test_get_experience_level_defaults_to_intermediate(svc, empty_session):
    """No DB settings, no session → 'intermediate'."""
    with patch.object(svc, "_load_settings", return_value={}):
        level = svc.get_experience_level(user_id=None, session=empty_session)
    assert level == "intermediate"


def test_get_experience_level_from_session(svc, empty_session):
    """Session value used when no user_id."""
    empty_session["experience_level"] = "advanced"
    with patch.object(svc, "_load_settings", return_value={}):
        level = svc.get_experience_level(user_id=None, session=empty_session)
    assert level == "advanced"


def test_get_experience_level_db_wins_over_session(svc, empty_session):
    """DB setting overrides session value."""
    empty_session["experience_level"] = "beginner"
    with patch.object(svc, "_load_settings", return_value={"experience_level": "advanced"}):
        level = svc.get_experience_level(user_id=42, session=empty_session)
    assert level == "advanced"


# --------------------------------------------------------------------------
# set_experience_level
# --------------------------------------------------------------------------

def test_set_experience_level_writes_session_and_db(svc, empty_session):
    """set_experience_level writes to session and calls _patch_settings."""
    with patch.object(svc, "_patch_settings") as mock_patch:
        svc.set_experience_level(user_id=1, session=empty_session, level="beginner")
    assert empty_session["experience_level"] == "beginner"
    mock_patch.assert_called_once_with(1, {"experience_level": "beginner"})


def test_set_experience_level_invalid_falls_back_to_intermediate(svc, empty_session):
    """Invalid level silently falls back to intermediate."""
    with patch.object(svc, "_patch_settings"):
        svc.set_experience_level(user_id=None, session=empty_session, level="wizard")
    assert empty_session["experience_level"] == "intermediate"


# --------------------------------------------------------------------------
# mark_step_complete
# --------------------------------------------------------------------------

def test_mark_step_complete_accumulates(svc, empty_session):
    """Steps accumulate and don't duplicate."""
    with patch.object(svc, "_load_settings", return_value={}), \
         patch.object(svc, "_patch_settings"):
        svc.mark_step_complete(user_id=None, session=empty_session, step=1)
        svc.mark_step_complete(user_id=None, session=empty_session, step=2)
        svc.mark_step_complete(user_id=None, session=empty_session, step=1)  # duplicate

    steps = empty_session["onboarding_steps_completed"]
    assert sorted(steps) == [1, 2]


def test_get_onboarding_progress_all_done_at_4_steps(svc, empty_session):
    """all_done fires once 4 steps are complete (not 7)."""
    with patch.object(svc, "_load_settings", return_value={
        "onboarding_steps_completed": [1, 2, 3, 4]
    }):
        progress = svc.get_onboarding_progress(user_id=1, session=empty_session)
    assert progress["all_done"] is True


def test_get_onboarding_progress_not_done_at_3_steps(svc, empty_session):
    """all_done is False with only 3 steps complete."""
    with patch.object(svc, "_load_settings", return_value={
        "onboarding_steps_completed": [1, 2, 3]
    }):
        progress = svc.get_onboarding_progress(user_id=1, session=empty_session)
    assert progress["all_done"] is False


# --------------------------------------------------------------------------
# skip_onboarding
# --------------------------------------------------------------------------

def test_skip_onboarding(svc, empty_session):
    """skip_onboarding sets skipped flag and calls patch."""
    with patch.object(svc, "_patch_settings") as mock_patch:
        svc.skip_onboarding(user_id=5, session=empty_session)
    assert empty_session["onboarding_skipped"] is True
    mock_patch.assert_called_once_with(5, {"onboarding_skipped": True})


def test_skip_onboarding_records_step(svc, empty_session):
    """skip_onboarding stores skipped_at_step when provided."""
    with patch.object(svc, "_patch_settings") as mock_patch:
        svc.skip_onboarding(user_id=5, session=empty_session, step=2)
    mock_patch.assert_called_once_with(5, {"onboarding_skipped": True, "onboarding_skipped_at_step": 2})


# --------------------------------------------------------------------------
# log_event
# --------------------------------------------------------------------------

def test_log_event_no_op_for_anonymous_user(svc):
    """log_event does nothing (no exception) when user_id is None."""
    with patch.object(svc, "_get_connection") as mock_conn:
        svc.log_event(user_id=None, event_type="step_completed", step=1)
    mock_conn.assert_not_called()


def test_log_event_inserts_row_for_authenticated_user(svc):
    """log_event inserts a row when user_id is set."""
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.__enter__ = lambda s: s
    mock_conn.__exit__ = MagicMock(return_value=False)
    mock_conn.cursor.return_value = mock_cur

    with patch.object(svc, "_get_connection", return_value=mock_conn):
        svc.log_event(user_id=42, event_type="step_completed", step=2)

    mock_cur.execute.assert_called_once()
    args = mock_cur.execute.call_args[0]
    assert "INSERT INTO onboarding_events" in args[0]
    assert args[1] == (42, "step_completed", 2)


def test_log_event_swallows_db_errors(svc):
    """log_event silently handles DB failures."""
    with patch.object(svc, "_get_connection", side_effect=Exception("db down")):
        svc.log_event(user_id=1, event_type="completed")  # must not raise


# --------------------------------------------------------------------------
# needs_onboarding_redirect — resume signal
# --------------------------------------------------------------------------

def test_needs_onboarding_redirect_returns_resume_when_mid_tour(svc, empty_session):
    """Returns 'resume' if beginner has started but not finished the tour."""
    empty_session["experience_level"] = "beginner"
    with patch.object(svc, "_load_settings", return_value={
        "experience_level": "beginner",
        "onboarding_steps_completed": [1, 2],
    }):
        result = svc.needs_onboarding_redirect(user_id=7, session=empty_session)
    assert result == "resume"


def test_needs_onboarding_redirect_returns_url_when_not_started(svc, empty_session):
    """Returns '/onboard' if beginner has never started."""
    empty_session["experience_level"] = "beginner"
    with patch.object(svc, "_load_settings", return_value={
        "experience_level": "beginner",
        "onboarding_steps_completed": [],
    }):
        result = svc.needs_onboarding_redirect(user_id=7, session=empty_session)
    assert result == "/onboard"


def test_needs_onboarding_redirect_returns_none_when_done(svc, empty_session):
    """Returns None for a beginner who has finished."""
    empty_session["experience_level"] = "beginner"
    with patch.object(svc, "_load_settings", return_value={
        "experience_level": "beginner",
        "onboarding_steps_completed": [1, 2, 3, 4],
    }):
        result = svc.needs_onboarding_redirect(user_id=7, session=empty_session)
    assert result is None


# --------------------------------------------------------------------------
# STAT_VISIBILITY
# --------------------------------------------------------------------------

def test_stat_visibility_beginner_hides_xg():
    """Beginners should not see xg or ict_index."""
    from services.learning_content import STAT_VISIBILITY
    beginner_stats = STAT_VISIBILITY["beginner"]
    assert "xg" not in beginner_stats
    assert "ict_index" not in beginner_stats
    assert "points" in beginner_stats


def test_stat_visibility_advanced_shows_all_key_stats():
    """Advanced users should see xg, xa, and ict_index."""
    from services.learning_content import STAT_VISIBILITY
    advanced_stats = STAT_VISIBILITY["advanced"]
    for stat in ("xg", "xa", "ict_index", "points", "form"):
        assert stat in advanced_stats, f"Expected '{stat}' in advanced stats"
