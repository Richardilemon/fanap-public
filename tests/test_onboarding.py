"""
Tests for OnboardingService.
Uses mocked DB so no live connection required.
"""
import json
import pytest
from unittest.mock import MagicMock, patch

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


# --------------------------------------------------------------------------
# skip_onboarding
# --------------------------------------------------------------------------

def test_skip_onboarding(svc, empty_session):
    """skip_onboarding sets skipped flag and calls patch."""
    with patch.object(svc, "_patch_settings") as mock_patch:
        svc.skip_onboarding(user_id=5, session=empty_session)
    assert empty_session["onboarding_skipped"] is True
    mock_patch.assert_called_once_with(5, {"onboarding_skipped": True})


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
