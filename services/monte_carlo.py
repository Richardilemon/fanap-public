"""
Monte Carlo Simulation Service
Captain decision engine using empirical point distributions.
"""
import logging
import random
from typing import Dict

logger = logging.getLogger(__name__)


def simulate_captain_choice(dist_a: dict, dist_b: dict, n_sims: int = 10_000) -> dict:
    """
    Simulate a captain decision between two players using empirical distributions.

    Samples from each player's historical points_array with replacement,
    applies the 2× captain multiplier, and compares outcomes.

    Args:
        dist_a: Distribution dict from get_player_distribution() for player A
        dist_b: Distribution dict for player B
        n_sims: Number of Monte Carlo simulations

    Returns:
        {
            'p_a_wins': float,              # P(A scores more as captain than B)
            'p_b_wins': float,              # P(B scores more as captain than A)
            'p_tie': float,                 # P(tie)
            'expected_a_advantage': float,  # E[A captain pts] - E[B captain pts]
            'p_a_haul': float,              # P(A ≥ 10 pts)
            'p_b_haul': float,
            'mean_a_as_captain': float,     # E[2 × A pts]
            'mean_b_as_captain': float,
            'verdict': str,
        }
    """
    arr_a = dist_a.get('points_array', [])
    arr_b = dist_b.get('points_array', [])

    if not arr_a or not arr_b:
        return {'error': 'Insufficient data for simulation'}

    a_wins = 0
    b_wins = 0
    ties = 0
    total_a_cap = 0.0
    total_b_cap = 0.0

    for _ in range(n_sims):
        pts_a = random.choice(arr_a) * 2  # captain multiplier
        pts_b = random.choice(arr_b) * 2

        total_a_cap += pts_a
        total_b_cap += pts_b

        if pts_a > pts_b:
            a_wins += 1
        elif pts_b > pts_a:
            b_wins += 1
        else:
            ties += 1

    p_a_wins = a_wins / n_sims
    p_b_wins = b_wins / n_sims
    p_tie = ties / n_sims
    mean_a = total_a_cap / n_sims
    mean_b = total_b_cap / n_sims
    advantage = mean_a - mean_b

    p_a_haul = dist_a.get('p_10plus', 0.0)
    p_b_haul = dist_b.get('p_10plus', 0.0)

    # Build verdict
    a_consistency = dist_a.get('consistency', 50)
    b_consistency = dist_b.get('consistency', 50)

    if abs(advantage) < 0.5:
        # Very close — use consistency as tiebreaker
        if a_consistency > b_consistency + 10:
            verdict = "A is safer (similar upside, higher consistency)"
        elif b_consistency > a_consistency + 10:
            verdict = "B is safer (similar upside, higher consistency)"
        else:
            verdict = "Coin flip — almost identical expected returns"
    elif advantage > 0:
        if p_a_haul > p_b_haul + 0.05:
            verdict = f"A has higher upside (E[cap]+{advantage:.1f} pts, haul P={p_a_haul:.0%})"
        else:
            verdict = f"A is the safer captain choice (E[cap]+{advantage:.1f} pts)"
    else:
        if p_b_haul > p_a_haul + 0.05:
            verdict = f"B has higher upside (E[cap]+{-advantage:.1f} pts, haul P={p_b_haul:.0%})"
        else:
            verdict = f"B is the safer captain choice (E[cap]+{-advantage:.1f} pts)"

    return {
        'p_a_wins': round(p_a_wins, 3),
        'p_b_wins': round(p_b_wins, 3),
        'p_tie': round(p_tie, 3),
        'expected_a_advantage': round(advantage, 2),
        'p_a_haul': round(p_a_haul, 3),
        'p_b_haul': round(p_b_haul, 3),
        'mean_a_as_captain': round(mean_a, 2),
        'mean_b_as_captain': round(mean_b, 2),
        'verdict': verdict,
        'n_sims': n_sims,
    }
