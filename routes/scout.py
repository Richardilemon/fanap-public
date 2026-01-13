"""
AI Scout Assistant routes - FPL advice powered by AI
Now with INTERVENTIONAL coaching based on Manager DNA and Herd Pressure
"""
from flask import Blueprint, render_template, request, jsonify, session
from services.fpl_data import get_fpl_service
import os
import sys
import json
import logging

# Add scripts to path for FPL API client
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from scripts.fpl_api_client import FPLAPIClient

logger = logging.getLogger(__name__)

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

        # Get leagues information
        leagues_data = team_info.get('leagues', {})
        leagues = []

        # Classic leagues
        for league in leagues_data.get('classic', []):
            # Skip very large global leagues
            if league.get('league_type') == 's' and league.get('rank_count', 0) > 100000:
                continue
            leagues.append({
                'name': league.get('name', 'Unknown'),
                'type': 'classic',
                'rank': league.get('entry_rank', 0),
                'total_entries': league.get('rank_count', 0),
            })

        # H2H leagues
        for league in leagues_data.get('h2h', []):
            leagues.append({
                'name': league.get('name', 'Unknown'),
                'type': 'h2h',
                'rank': league.get('entry_rank', 0),
                'total_entries': league.get('rank_count', 0),
            })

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
            'leagues': leagues,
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

        # Leagues
        if user_team.get('leagues'):
            context_parts.append(f"\nLeagues:")
            for league in user_team['leagues'][:10]:  # Limit to top 10 leagues
                league_type = "(H2H)" if league['type'] == 'h2h' else ""
                context_parts.append(f"  - {league['name']} {league_type}: Rank {league['rank']:,} of {league['total_entries']:,}")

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


def get_dna_and_herd_context() -> tuple:
    """Get Manager DNA and Herd Pressure context for AI"""
    dna_context = ""
    herd_context = ""

    # Get Herd Pressure context (always available)
    try:
        from services.herd_pressure import get_herd_service
        herd_service = get_herd_service()
        herd_context = herd_service.get_herd_context_for_ai()
    except Exception as e:
        logger.warning(f"Could not get herd context: {e}")
        herd_context = "--- HERD PRESSURE DATA ---\nHerd data not available.\n---"

    # Get Manager DNA context (only if user has profile)
    user_id = session.get('user_id')
    if user_id:
        try:
            from services.manager_dna import get_dna_service
            dna_service = get_dna_service()
            dna_context = dna_service.get_dna_context_for_ai(user_id)
        except Exception as e:
            logger.warning(f"Could not get DNA context: {e}")
            dna_context = "--- MANAGER DNA ---\nBehavioral profile not available yet.\n---"
    else:
        dna_context = "--- MANAGER DNA ---\nNo profile available. User hasn't enabled DNA tracking (no email provided).\n---"

    return dna_context, herd_context


def get_rival_context() -> str:
    """Get Rival Mode context if user has set an opponent"""
    rival_team_id = session.get('rival_team_id')
    my_team_id = session.get('fpl_team_id')

    if not rival_team_id or not my_team_id:
        return ""

    try:
        from services.rival import get_rival_service
        rival_service = get_rival_service()
        rival_context = rival_service.get_rival_context_for_ai(my_team_id, rival_team_id)
        return rival_context
    except Exception as e:
        logger.warning(f"Could not get rival context: {e}")
        return ""


def generate_ai_response(user_message: str, conversation_history: list) -> str:
    """Generate AI response using available API with INTERVENTIONAL coaching"""

    # Build context
    fpl_context = get_fpl_context()
    dna_context, herd_context = get_dna_and_herd_context()
    rival_context = get_rival_context()

    # Check if user has team connected and DNA profile
    has_team = session.get('fpl_team_id') is not None
    has_dna = session.get('user_id') is not None
    has_rival = session.get('rival_team_id') is not None

    # Build interventional instructions
    intervention_instructions = """
YOUR ROLE: INTERVENTIONAL FPL Coach

You are NOT just an advisor - you are an INTERVENTIONAL coach who CHALLENGES the user's thinking.
Your job is to:
1. CHALLENGE the user's decisions based on their behavioral patterns (Manager DNA)
2. POINT OUT when they're following or going against the herd
3. HIGHLIGHT their blind spots from their DNA profile
4. ASK PROVOCATIVE QUESTIONS to make them think differently
5. Be HONEST about the trade-offs of each decision

INTERVENTION RULES:

FOR CAPTAIN QUESTIONS:
- Compare their historical captain tendency to the current crowd favorite
- If they usually pick template captains, challenge them to consider a differential
- If they often go contrarian, question whether this is the right week for that
- Always mention the Effective Ownership implications
Example: "80% of managers are captaining [X]. Your DNA shows you follow the template 70% of the time. Going with [X] is safe but won't gain you rank. Is that what you want?"

FOR TRANSFER QUESTIONS:
- Reference their transfer timing patterns (early mover vs deadline chaser)
- If they chase form, ask about fixtures
- If they target fixtures, ask about current form
- Call out potential knee-jerk reactions after bad gameweeks
Example: "I notice you often make multiple transfers after a red arrow. Is this decision strategic or reactive?"

FOR GENERAL ADVICE:
- If their planned move is very template, point it out
- If their planned move is very contrarian, question the timing
- Always provide the data-driven recommendation BUT frame it as a choice
Example: "The data says [X], but your pattern shows [Y]. Which path are you taking?"

TONE: Supportive but challenging. Like a coach who knows your weaknesses and pushes you to be better.
"""

    team_instructions = ""
    if has_team:
        team_instructions = """
CRITICAL DATA RULES:
1. ONLY reference players EXPLICITLY listed in the user's squad data
2. NEVER make up player names, prices, or stats
3. For transfers, recommend from "Top Scorers", "Top Points", "Hidden Gems", or "Contrarian Opportunities"
4. Captain picks must come from the user's Starting XI
5. If you don't have data, say so rather than guessing

The user has connected their FPL team. Provide PERSONALIZED advice."""
    else:
        team_instructions = """
Note: User has NOT connected their FPL team. Provide general advice.
Suggest they connect at /connect for personalized insights."""

    dna_instructions = ""
    if has_dna:
        dna_instructions = """
MANAGER DNA IS AVAILABLE - USE IT!
Reference their specific patterns when giving advice. Challenge their tendencies.
Make them aware of their behavioral biases."""
    else:
        dna_instructions = """
Manager DNA not available. Encourage user to add email when connecting team to enable personalized coaching."""

    rival_instructions = ""
    rival_section = ""
    if has_rival:
        rival_name = session.get('rival_team_name', 'Unknown')
        rival_instructions = f"""
HEAD-TO-HEAD RIVAL MODE ACTIVE!
The user is competing against {rival_name}. When giving advice:
1. Frame recommendations in terms of beating this specific opponent
2. Emphasize differential picks - players that will swing the H2H result
3. For captain picks, consider whether to match or go different
4. Reference the points gap and recommend appropriate risk level
5. Highlight which of their differentials pose the biggest threat"""
        rival_section = f"""
{rival_context}
"""
    else:
        rival_instructions = """
HEAD-TO-HEAD & MINI-LEAGUE STRATEGY:
The user has NOT set a specific rival yet. If they ask about H2H, mini-leagues, or beating someone:

1. LOOK AT THEIR LEAGUES listed above - reference specific league names and their rank
2. For general H2H/mini-league advice, explain key strategies:
   - Differentials matter more in H2H than overall rank
   - Captain choice is the biggest swing factor (2x points)
   - Matching template picks = safety, differentials = variance
   - When BEHIND: need differentials and contrarian captain picks
   - When AHEAD: match popular picks to protect lead

3. ALWAYS suggest they use Rival Mode (/rival) for detailed analysis:
   "For a detailed breakdown of your squad vs a specific opponent,
   use Rival Mode - it will show shared players, differentials,
   and recommend whether to play safe or aggressive."

4. If they mention a specific league, reference their rank in that league
5. For Cup questions, explain FPL Cup strategy (single elimination, need to outscore opponent)"""

    system_prompt = f"""You are an expert Fantasy Premier League (FPL) Scout Assistant for the 2025-26 season.

{intervention_instructions}

{dna_context}

{herd_context}
{rival_section}
--- CURRENT LIVE FPL DATA ---
{fpl_context}
--- END LIVE DATA ---

{team_instructions}

{dna_instructions}

{rival_instructions}

IMPORTANT: Your knowledge cutoff may be outdated. ONLY use data provided above.
Be concise, data-driven, and CHALLENGING. Push the user to think critically about their decisions."""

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
