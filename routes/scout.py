"""
AI Scout Assistant routes - FPL advice powered by AI
"""
from flask import Blueprint, render_template, request, jsonify, session
from services.fpl_data import get_fpl_service
import os
import sys
import json

# Add scripts to path for FPL API client
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from scripts.fpl_api_client import FPLAPIClient

scout_bp = Blueprint('scout', __name__)

# Shared FPL client
_fpl_client = None


def get_fpl_client() -> FPLAPIClient:
    """Get shared FPL client"""
    global _fpl_client
    if _fpl_client is None:
        _fpl_client = FPLAPIClient()
    return _fpl_client

# Check for API key
ANTHROPIC_API_KEY = os.getenv('ANTHROPIC_API_KEY')
OPENAI_API_KEY = os.getenv('OPENAI_API_KEY')


def get_user_team_context():
    """Get the user's FPL team data if connected"""
    team_id = session.get('fpl_team_id')
    print(f"[SCOUT DEBUG] team_id from session: {team_id}")
    if not team_id:
        print("[SCOUT DEBUG] No team_id in session, returning None")
        return None

    try:
        client = get_fpl_client()
        service = get_fpl_service()
        print(f"[SCOUT DEBUG] Got client and service")

        # Get bootstrap data for player info
        bootstrap = client.get_bootstrap_static()
        if not bootstrap:
            return None

        # Build lookups
        players_map = {p['id']: p for p in bootstrap.get('elements', [])}
        teams_map = {t['id']: t for t in bootstrap.get('teams', [])}
        positions_map = {p['id']: p for p in bootstrap.get('element_types', [])}

        # Get current gameweek
        current_gw = service.get_current_gameweek()

        # Get team picks and info
        print(f"[SCOUT DEBUG] Fetching picks for team {team_id}, GW {current_gw}")
        my_team_data = client.get_team_picks(team_id, current_gw)
        team_info = client.get_team_info(team_id)
        print(f"[SCOUT DEBUG] my_team_data: {bool(my_team_data)}, team_info: {bool(team_info)}")

        if not my_team_data or not team_info:
            print("[SCOUT DEBUG] Missing team data, returning None")
            return None

        # Process picks
        picks = my_team_data.get('picks', [])
        starting_xi = []
        subs = []
        captain = None
        vice_captain = None

        for pick in picks:
            player_id = pick['element']
            player_info = players_map.get(player_id, {})
            team_info_player = teams_map.get(player_info.get('team'), {})
            position_info = positions_map.get(player_info.get('element_type'), {})

            player_data = {
                'name': player_info.get('web_name', 'Unknown'),
                'team': team_info_player.get('short_name', '???'),
                'position': position_info.get('singular_name_short', '?'),
                'price': player_info.get('now_cost', 0) / 10,
                'total_points': player_info.get('total_points', 0),
                'form': player_info.get('form', '0.0'),
                'is_captain': pick.get('is_captain', False),
                'is_vice_captain': pick.get('is_vice_captain', False),
                'news': player_info.get('news', ''),
                'chance_playing': player_info.get('chance_of_playing_next_round'),
            }

            if pick.get('is_captain'):
                captain = player_data
            if pick.get('is_vice_captain'):
                vice_captain = player_data

            if pick['position'] <= 11:
                starting_xi.append(player_data)
            else:
                subs.append(player_data)

        # Get team summary
        entry_history = my_team_data.get('entry_history', {})
        ft_info = client.get_free_transfers(team_id)

        # Get fixture difficulty for squad teams
        squad_teams = list(set(p['team'] for p in starting_xi + subs))
        fdr_matrix = service.get_fixture_difficulty_matrix(3)

        team_fixtures = {}
        for team_data in fdr_matrix.get('teams', []):
            if team_data['short_name'] in squad_teams:
                fixtures = team_data.get('fixtures', [])[:3]
                team_fixtures[team_data['short_name']] = fixtures

        # Get chip availability
        team_history = client.get_team_history(team_id)
        chips_used = team_history.get('chips', []) if team_history else []

        # Determine which chips are available
        is_second_half = current_gw >= 20
        all_chip_names = ['wildcard', 'freehit', 'bboost', '3xc']
        chips_available = []
        chips_unavailable = []

        for chip_name in all_chip_names:
            first_half_use = any(c['name'] == chip_name and c.get('event', 0) < 20 for c in chips_used)
            second_half_use = any(c['name'] == chip_name and c.get('event', 0) >= 20 for c in chips_used)

            if is_second_half:
                available = not second_half_use
            else:
                available = not first_half_use

            chip_label = {
                'wildcard': 'Wildcard',
                'freehit': 'Free Hit',
                'bboost': 'Bench Boost',
                '3xc': 'Triple Captain'
            }.get(chip_name, chip_name)

            if available:
                chips_available.append(chip_label)
            else:
                chips_unavailable.append(chip_label)

        return {
            'manager_name': f"{team_info.get('player_first_name', '')} {team_info.get('player_last_name', '')}".strip(),
            'team_name': team_info.get('name', 'Unknown'),
            'total_points': team_info.get('summary_overall_points', 0),
            'overall_rank': team_info.get('summary_overall_rank', 0),
            'team_value': entry_history.get('value', 0) / 10,
            'bank': entry_history.get('bank', 0) / 10,
            'free_transfers': ft_info.get('free_transfers', 1),
            'remaining_transfers': ft_info.get('remaining_transfers', 0),
            'starting_xi': starting_xi,
            'subs': subs,
            'captain': captain,
            'vice_captain': vice_captain,
            'team_fixtures': team_fixtures,
            'chips_available': chips_available,
            'chips_used': chips_unavailable,
        }
    except Exception as e:
        print(f"[SCOUT DEBUG] Error fetching user team context: {e}")
        import traceback
        traceback.print_exc()
        return None


def get_fpl_context():
    """Build context about current FPL state for the AI"""
    service = get_fpl_service()

    context_parts = []

    # Current gameweek
    gw = service.get_current_gameweek()
    context_parts.append(f"Current Gameweek: {gw}")

    # User's team data (if connected)
    user_team = get_user_team_context()
    if user_team:
        context_parts.append(f"\n--- USER'S FPL TEAM ---")
        context_parts.append(f"Manager: {user_team['manager_name']}")
        context_parts.append(f"Team Name: {user_team['team_name']}")
        context_parts.append(f"Total Points: {user_team['total_points']} | Overall Rank: {user_team['overall_rank']:,}")
        context_parts.append(f"Team Value: £{user_team['team_value']}m | Bank: £{user_team['bank']}m")
        context_parts.append(f"Free Transfers: {user_team['free_transfers']} (Remaining: {user_team['remaining_transfers']})")

        # Chips
        if user_team.get('chips_available'):
            context_parts.append(f"Chips AVAILABLE: {', '.join(user_team['chips_available'])}")
        if user_team.get('chips_used'):
            context_parts.append(f"Chips ALREADY USED this half: {', '.join(user_team['chips_used'])}")

        if user_team['captain']:
            c = user_team['captain']
            context_parts.append(f"Current Captain: {c['name']} ({c['team']}) - {c['total_points']} pts, form {c['form']}")

        if user_team['vice_captain']:
            vc = user_team['vice_captain']
            context_parts.append(f"Vice Captain: {vc['name']} ({vc['team']})")

        # Starting XI
        context_parts.append(f"\nStarting XI:")
        for p in user_team['starting_xi']:
            fixtures = user_team['team_fixtures'].get(p['team'], [])
            fixtures_str = ", ".join([f"{f['opponent']}({f['difficulty']})" for f in fixtures[:3]]) if fixtures else "N/A"
            flag = ""
            if p['chance_playing'] is not None and p['chance_playing'] < 100:
                flag = f" [⚠️ {p['chance_playing']}% chance]"
            if p['news']:
                flag += f" [{p['news']}]"
            captain_mark = " (C)" if p['is_captain'] else " (VC)" if p['is_vice_captain'] else ""
            context_parts.append(f"  - {p['name']}{captain_mark} ({p['team']}, {p['position']}) - £{p['price']}m, {p['total_points']} pts, form {p['form']} | Next: {fixtures_str}{flag}")

        # Subs
        context_parts.append(f"\nBench:")
        for p in user_team['subs']:
            fixtures = user_team['team_fixtures'].get(p['team'], [])
            fixtures_str = ", ".join([f"{f['opponent']}({f['difficulty']})" for f in fixtures[:3]]) if fixtures else "N/A"
            context_parts.append(f"  - {p['name']} ({p['team']}, {p['position']}) - £{p['price']}m, {p['total_points']} pts | Next: {fixtures_str}")

        context_parts.append(f"--- END USER'S TEAM ---\n")

    # Top scorers
    top_scorers = service.get_top_scorers(5)
    if top_scorers:
        scorers_str = ", ".join([f"{p['player_name']} ({p['total_goals']} goals)" for p in top_scorers])
        context_parts.append(f"Top Scorers: {scorers_str}")

    # Top points
    top_points = service.get_top_points(5)
    if top_points:
        points_str = ", ".join([f"{p['player_name']} ({p['total_points']} pts)" for p in top_points])
        context_parts.append(f"Top Points: {points_str}")

    # Hidden gems
    gems = service.get_hidden_gems(max_ownership=5.0, limit=5)
    if gems:
        gems_str = ", ".join([f"{g['player_name']} (£{g['current_price']}m, {g['ownership']}% owned, {g['points_last_5']} pts last 5)" for g in gems])
        context_parts.append(f"Hidden Gems (under 5% ownership): {gems_str}")

    # Add top players by position for transfer recommendations
    try:
        client = get_fpl_client()
        bootstrap = client.get_bootstrap_static()
        if bootstrap:
            elements = bootstrap.get('elements', [])
            teams_map = {t['id']: t['short_name'] for t in bootstrap.get('teams', [])}
            positions_map = {1: 'GKP', 2: 'DEF', 3: 'MID', 4: 'FWD'}

            context_parts.append(f"\n--- TRANSFER TARGETS BY POSITION ---")

            for pos_id, pos_name in positions_map.items():
                # Filter players by position, sort by total_points
                pos_players = [p for p in elements if p['element_type'] == pos_id and p.get('status') == 'a']
                pos_players.sort(key=lambda x: x.get('total_points', 0), reverse=True)

                # Get top 5 by points
                top_by_points = pos_players[:5]
                if top_by_points:
                    players_str = ", ".join([
                        f"{p['web_name']} ({teams_map.get(p['team'], '???')}, £{p['now_cost']/10}m, {p['total_points']}pts, form {p.get('form', '0')})"
                        for p in top_by_points
                    ])
                    context_parts.append(f"Top {pos_name}: {players_str}")

                # Get best value (points per million) for budget options
                budget_threshold = {'GKP': 5.5, 'DEF': 5.5, 'MID': 7.0, 'FWD': 7.5}
                budget_players = [p for p in pos_players if p['now_cost'] / 10 <= budget_threshold[pos_name] and p['total_points'] > 30]
                budget_players.sort(key=lambda x: x.get('total_points', 0) / max(x['now_cost'] / 10, 0.1), reverse=True)
                top_budget = budget_players[:3]
                if top_budget:
                    budget_str = ", ".join([
                        f"{p['web_name']} ({teams_map.get(p['team'], '???')}, £{p['now_cost']/10}m, {p['total_points']}pts)"
                        for p in top_budget
                    ])
                    context_parts.append(f"Budget {pos_name} (value picks): {budget_str}")

            # In-form players (highest form rating)
            in_form = sorted([p for p in elements if p.get('status') == 'a' and float(p.get('form', 0)) > 5],
                           key=lambda x: float(x.get('form', 0)), reverse=True)[:8]
            if in_form:
                form_str = ", ".join([
                    f"{p['web_name']} ({teams_map.get(p['team'], '???')}, {positions_map.get(p['element_type'], '?')}, form {p.get('form', '0')})"
                    for p in in_form
                ])
                context_parts.append(f"In-Form Players: {form_str}")

            context_parts.append(f"--- END TRANSFER TARGETS ---")

    except Exception as e:
        print(f"Error fetching transfer targets: {e}")

    return "\n".join(context_parts)


def generate_ai_response(user_message: str, conversation_history: list) -> str:
    """Generate AI response using available API"""

    # Build system prompt
    fpl_context = get_fpl_context()
    # Check if user has team connected
    has_team = session.get('fpl_team_id') is not None

    team_instructions = ""
    if has_team:
        team_instructions = """
CRITICAL RULES - YOU MUST FOLLOW THESE:
1. ONLY reference players that are EXPLICITLY listed in the user's squad data above
2. NEVER make up or guess player names, prices, or stats - use ONLY the data provided
3. NEVER recommend players for transfers unless they are in the "Top Scorers", "Top Points", or "Hidden Gems" lists above
4. When discussing captain picks, ONLY suggest players from the user's Starting XI listed above
5. When discussing bench players, ONLY mention the players listed under "Bench:" above
6. If you don't have specific data about something, say "I don't have that information" rather than guessing
7. The user's ACTUAL squad is listed above - use those exact player names

The user has connected their FPL team. Provide PERSONALIZED advice using ONLY the data above."""
    else:
        team_instructions = """
Note: The user has NOT connected their FPL team yet. Provide general advice based on league-wide data.
You can suggest they connect their team at /connect for personalized advice."""

    system_prompt = f"""You are an expert Fantasy Premier League (FPL) Scout Assistant for the 2025-26 season.

CURRENT LIVE DATA (use ONLY this data, do not make up any information):
{fpl_context}
{team_instructions}

IMPORTANT: Your knowledge cutoff may be outdated. ONLY use the player names, prices, points, and stats provided above. Do NOT reference players or stats from your training data as they may be incorrect or outdated.

Your expertise includes:
- Captain picks from the user's ACTUAL squad (listed above)
- Transfer suggestions using ONLY players from Top Scorers, Top Points, or Hidden Gems lists above
- Chip strategy advice based on the user's available chips listed above
- Fixture analysis using the difficulty ratings provided above

Be concise and data-driven. ONLY mention players and stats that appear in the data above."""

    # Try Anthropic first
    if ANTHROPIC_API_KEY:
        try:
            import anthropic
            client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

            messages = []
            for msg in conversation_history:
                messages.append({"role": msg["role"], "content": msg["content"]})
            messages.append({"role": "user", "content": user_message})

            response = client.messages.create(
                model="claude-3-haiku-20240307",
                max_tokens=1024,
                system=system_prompt,
                messages=messages
            )
            return response.content[0].text
        except Exception as e:
            print(f"Anthropic API error: {e}")

    # Try OpenAI
    if OPENAI_API_KEY:
        try:
            import openai
            client = openai.OpenAI(api_key=OPENAI_API_KEY)

            messages = [{"role": "system", "content": system_prompt}]
            for msg in conversation_history:
                messages.append({"role": msg["role"], "content": msg["content"]})
            messages.append({"role": "user", "content": user_message})

            response = client.chat.completions.create(
                model="gpt-3.5-turbo",
                messages=messages,
                max_tokens=1024
            )
            return response.choices[0].message.content
        except Exception as e:
            print(f"OpenAI API error: {e}")

    # Fallback - rule-based response
    return generate_fallback_response(user_message)


def generate_fallback_response(user_message: str) -> str:
    """Generate a helpful response without AI API"""
    service = get_fpl_service()
    message_lower = user_message.lower()

    # Captain suggestions
    if any(word in message_lower for word in ['captain', 'cap', 'armband']):
        top_points = service.get_top_points(3)
        if top_points:
            response = "**Captain Picks for this week:**\n\n"
            for i, p in enumerate(top_points, 1):
                response += f"{i}. **{p['player_name']}** ({p['team']}) - {p['total_points']} total points\n"
            response += "\nConsider fixture difficulty and home/away status when making your final decision."
            return response

    # Transfer suggestions
    if any(word in message_lower for word in ['transfer', 'buy', 'sell', 'bring in']):
        gems = service.get_hidden_gems(max_ownership=10.0, limit=5)
        if gems:
            response = "**Transfer Targets (Low Ownership, High Returns):**\n\n"
            for g in gems:
                response += f"- **{g['player_name']}** ({g['team']}) - £{g['current_price']}m, {g['ownership']}% owned, {g['points_last_5']} pts (last 5 GWs)\n"
            return response

    # Differential suggestions
    if any(word in message_lower for word in ['differential', 'punt', 'unique']):
        gems = service.get_hidden_gems(max_ownership=3.0, limit=5)
        if gems:
            response = "**Differential Picks (Under 3% Ownership):**\n\n"
            for g in gems:
                response += f"- **{g['player_name']}** ({g['team']}) - £{g['current_price']}m, only {g['ownership']}% owned!\n"
            return response

    # Top scorers
    if any(word in message_lower for word in ['goal', 'scorer', 'forward', 'striker']):
        scorers = service.get_top_scorers(5)
        if scorers:
            response = "**Top Goal Scorers:**\n\n"
            for i, p in enumerate(scorers, 1):
                response += f"{i}. {p['player_name']} - {p['total_goals']} goals\n"
            return response

    # Default helpful response
    return """I can help you with FPL decisions! Try asking me about:

- **Captain picks** - "Who should I captain this week?"
- **Transfers** - "Who should I transfer in?"
- **Differentials** - "Give me some differential picks"
- **Top scorers** - "Who are the top scorers?"

*Note: For more detailed AI-powered advice, please configure an API key (Anthropic or OpenAI) in your environment.*"""


@scout_bp.route('/scout')
def scout():
    """AI Scout Assistant page"""
    # Initialize conversation in session
    if 'scout_history' not in session:
        session['scout_history'] = []

    # Check if team is connected
    team_connected = session.get('fpl_team_id') is not None

    return render_template(
        'scout.html',
        conversation=session.get('scout_history', []),
        has_api_key=bool(ANTHROPIC_API_KEY or OPENAI_API_KEY),
        team_connected=team_connected,
        active_page='scout'
    )


@scout_bp.route('/scout/chat', methods=['POST'])
def scout_chat():
    """Handle chat message"""
    data = request.get_json()
    user_message = data.get('message', '').strip()

    if not user_message:
        return jsonify({'error': 'No message provided'}), 400

    # Get conversation history
    history = session.get('scout_history', [])

    # Generate response
    ai_response = generate_ai_response(user_message, history)

    # Update history
    history.append({'role': 'user', 'content': user_message})
    history.append({'role': 'assistant', 'content': ai_response})

    # Keep only last 10 messages
    session['scout_history'] = history[-10:]

    return jsonify({
        'response': ai_response,
        'user_message': user_message
    })


@scout_bp.route('/scout/clear', methods=['POST'])
def scout_clear():
    """Clear conversation history"""
    session['scout_history'] = []
    return jsonify({'status': 'cleared'})
