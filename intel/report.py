"""
intel/report.py — Terminal and markdown report generation.
"""
import os

from intel.analyse import safe_int, safe_float

DATA_DIR = "data"


def _box(title, width=70):
    bar = '─' * (width - 2)
    return f"┌{bar}┐\n│  {title:<{width-4}}│\n└{bar}┘"


def generate_report(data, quiet=False):
    """Print pre-GW report to terminal."""
    if quiet:
        return

    gw = data['gameweek']
    deadline = data['deadline']

    print()
    print(_box(f"FPL INTEL — GAMEWEEK {gw}  |  Deadline: {deadline}"))
    print()

    print("═" * 70)
    print("  CAPTAINCY ANALYSIS")
    print("═" * 70)
    for i, c in enumerate(data['captain_candidates'], 1):
        dgw = ' DGW' if c.get('is_dgw') else ''
        print(f"  {i}. {c['name']:<20} £{c['cost']:.1f}m  |  Score: {c['captain_score']:>5.1f}/100{dgw}")
        print(f"     {c['team']} vs {c['fixtures_str']:<20} FDR:{c['primary_fdr']}  |  {c['ownership_label']} ({c['ownership']:.1f}% own)")
        print(f"     Form:{c['form']:.1f}  xGI/90:{c['xgi_per_90']:.3f}  Net Δ:{c['net_transfers']:+,}")
        print(f"     Scores → Form:{c['form_score']:.0f} Fix:{c['fixture_score']:.0f} xGI:{c['xgi_score']:.0f} Mom:{c['momentum_score']:.0f}")
        p10 = c.get('p_10plus')
        cons = c.get('consistency')
        if p10 is not None and cons is not None:
            print(f"     Probability → P(10+):{p10:.0%}  Consistency:{cons:.0f}/100")
        print()

    kj_sells = [p for p in data['kneejerk_sells'] if p['is_kneejerk']]
    bb_buys = [p for p in data['bandwagon_buys'] if p['is_bandwagon']]

    if kj_sells or bb_buys:
        print("═" * 70)
        print("  KNEE-JERK ALERTS")
        print("═" * 70)
        if kj_sells:
            print("  QUESTIONABLE SELLS:")
            for p in kj_sells:
                print(f"  • {p['name']:<20} Form:{p['form']:.1f}  xGI/90:{p['xgi_per_90']:.3f}  "
                      f"Next: {p['fixtures_str']} (FDR {p['primary_fdr']})")
            print()
        if bb_buys:
            print("  BANDWAGON BUYS (one good GW + tough fixture):")
            for p in bb_buys:
                print(f"  • {p['name']:<20} GW pts:{p['event_points']}  "
                      f"Next: {p['fixtures_str']} (FDR {p['primary_fdr']})")
            print()

    print("═" * 70)
    print("  TOP TRANSFERS IN")
    print("═" * 70)
    for p in data['transfers_in_top10'][:5]:
        dgw = ' DGW' if p.get('is_dgw') else ''
        print(f"  {p['name']:<20} +{p['transfers_in']:>8,}  |  {p['fixtures_str']}{dgw}  (FDR {p['primary_fdr']})")
    print()

    print("═" * 70)
    print("  TOP TRANSFERS OUT")
    print("═" * 70)
    for p in data['transfers_out_top10'][:5]:
        print(f"  {p['name']:<20} -{p['transfers_out']:>8,}  |  {p['fixtures_str']}  (FDR {p['primary_fdr']})")
    print()

    if data['mispricing_candidates']:
        print("═" * 70)
        print("  MISPRICING WATCH (ranked by market vs stats gap)")
        print("═" * 70)
        for p in data['mispricing_candidates']:
            opp = ' <- IMMEDIATE OPP' if p.get('immediate_opportunity') else ''
            print(f"  {p['name']:<20} £{p['cost']:.1f}m  {p['ownership']:.1f}% own  "
                  f"xGI/90:{p['xgi_per_90']:.3f}  gap:{p['gap']}{opp}")
        print()

    if data['differentials']:
        print("═" * 70)
        print("  DIFFERENTIALS (<10% own, form>5, >600 mins)")
        print("═" * 70)
        for p in data['differentials']:
            print(f"  {p['name']:<20} £{p['cost']:.1f}m  {p['ownership']:.1f}% own  "
                  f"Form:{p['form']:.1f}  {p['fixtures_str']}  (FDR {p['primary_fdr']})")
        print()

    standout = data['fixtures']['standout']
    avoid = data['fixtures']['avoid']
    if standout or avoid:
        print("═" * 70)
        print("  FIXTURE ANALYSIS")
        print("═" * 70)
        if standout:
            print("  STANDOUT (FDR <= 2):")
            for f in standout:
                print(f"    {f['home_team']} (FDR{f['home_fdr']}) vs {f['away_team']} (FDR{f['away_fdr']})")
        if avoid:
            print("  AVOID (both FDR >= 4):")
            for f in avoid:
                print(f"    {f['home_team']} (FDR{f['home_fdr']}) vs {f['away_team']} (FDR{f['away_fdr']})")
        print()

    print(f"  Snapshot: {data['snapshot_taken']}")
    print()


def generate_postgw_report(pre_data, post_data, quiet=False):
    """Print post-GW captain verdict report to terminal."""
    if quiet:
        return

    gw = pre_data['gameweek']
    print()
    print(_box(f"POST-GW {gw} ANALYSIS — Decision Quality"))
    print()

    print("═" * 70)
    print("  CAPTAIN VERDICTS")
    print("═" * 70)
    for r in post_data.get('captain_results', []):
        pts = r.get('actual_points', 0)
        score = r.get('captain_score', 0)
        verdict = r.get('verdict', '')
        print(f"  {r['name']:<20} Score:{score:>5.1f}  Pts:{pts:>3}  {verdict}")
    print()

    kr = post_data.get('kneejerk_results', {})
    kj_flagged = [p for p in kr.get('kneejerk_sells', []) if p.get('is_kneejerk')]
    if kj_flagged:
        print("═" * 70)
        print("  KNEE-JERK SELL REVIEW")
        print("═" * 70)
        for p in kj_flagged:
            pts = p.get('actual_points', '?')
            print(f"  {p['name']:<20} Pts scored: {pts}  "
                  f"({'You were right' if safe_int(pts) < 4 else 'Sold too early'})")
        print()

    tweets = post_data.get('tweet_summaries', [])
    if tweets:
        print("═" * 70)
        print("  TWEET SUMMARIES")
        print("═" * 70)
        for i, tweet in enumerate(tweets, 1):
            print(f"\n  [{i}] ({len(tweet)} chars)")
            print(f"  {tweet}")
        print()


def build_tweet_summaries(pre_data, captain_results):
    tweets = []
    gw = pre_data['gameweek']

    top = captain_results[0] if captain_results else None
    if top:
        t = (f"GW{gw} captain analysis: {top['name']} scored {top['actual_points']}pts "
             f"(algorithm score: {top['captain_score']:.0f}/100) — {top['verdict'].split(' ', 1)[0]} "
             f"decision, {top['verdict'].split('+ ', 1)[-1].lower()} #FPL")
        tweets.append(t[:280])

    mispr = [p for p in pre_data.get('mispricing_candidates', []) if p.get('immediate_opportunity')]
    if mispr:
        names = ', '.join(p['name'] for p in mispr[:3])
        t = (f"GW{gw} #FPL mispricing alert: {names} ranked far higher by xGI/90 than by "
             f"ownership — good fixtures this week. Are managers sleeping on them?")
        tweets.append(t[:280])

    kj = [p for p in pre_data.get('kneejerk_sells', []) if p.get('is_kneejerk')]
    if kj:
        names = ', '.join(p['name'] for p in kj[:2])
        t = (f"GW{gw} #FPL knee-jerk check: {names} being sold en masse despite form>4 "
             f"and favourable fixtures. Selling the dip or the smart play?")
        tweets.append(t[:280])

    return tweets[:3]


def generate_markdown_report(gw, pre_data, post_data):
    """Write Reddit-style markdown report to data/gw{N}_report.md."""
    os.makedirs(DATA_DIR, exist_ok=True)
    path = os.path.join(DATA_DIR, f"gw{gw}_report.md")
    lines = []

    lines.append(f"# GW{gw} Decision Quality Report\n")
    lines.append(f"*Snapshot taken: {pre_data['snapshot_taken']}*\n")
    lines.append(f"*Deadline: {pre_data['deadline']}*\n\n---\n")

    lines.append("## Captain Analysis\n")
    lines.append("| # | Player | Score | Form | xGI/90 | Ownership | Fixture | Verdict |\n")
    lines.append("|---|--------|-------|------|--------|-----------|---------|----------|\n")
    captain_results = post_data.get('captain_results', pre_data.get('captain_candidates', []))
    for i, c in enumerate(captain_results, 1):
        pts_str = f"{c['actual_points']}pts" if 'actual_points' in c else ''
        verdict = c.get('verdict', '')
        lines.append(
            f"| {i} | **{c['name']}** | {c['captain_score']:.0f}/100 | {c['form']:.1f} | "
            f"{c['xgi_per_90']:.3f} | {c['ownership']:.1f}% ({c['ownership_label']}) | "
            f"{c['fixtures_str']} FDR{c['primary_fdr']} | {pts_str} {verdict} |\n"
        )
    lines.append("\n")

    lines.append("## The Knee-Jerk Check\n")
    kj_sells = [p for p in pre_data.get('kneejerk_sells', []) if p['is_kneejerk']]
    bb_buys = [p for p in pre_data.get('bandwagon_buys', []) if p['is_bandwagon']]

    if kj_sells:
        lines.append("### Questionable Sells\n")
        lines.append("These players are being heavily sold despite good form and favourable fixtures:\n\n")
        for p in kj_sells:
            kj_res = {}
            if post_data:
                for r in post_data.get('kneejerk_results', {}).get('kneejerk_sells', []):
                    if r['id'] == p['id']:
                        kj_res = r
                        break
            pts_note = f" *(scored {kj_res['actual_points']}pts)*" if kj_res.get('actual_points') is not None else ''
            lines.append(f"- **{p['name']}** £{p['cost']:.1f}m — Form {p['form']:.1f}, "
                         f"xGI/90 {p['xgi_per_90']:.3f}, Next: {p['fixtures_str']} (FDR {p['primary_fdr']}){pts_note}\n")
        lines.append("\n")
    else:
        lines.append("No obvious knee-jerk sells detected this week.\n\n")

    if bb_buys:
        lines.append("### Bandwagon Buys to Avoid\n")
        lines.append("One big GW doesn't justify buying into a tough fixture:\n\n")
        for p in bb_buys:
            lines.append(f"- **{p['name']}** £{p['cost']:.1f}m — {p['event_points']} pts last GW, "
                         f"next: {p['fixtures_str']} (FDR {p['primary_fdr']})\n")
        lines.append("\n")

    lines.append("## Mispricing Watch\n")
    mispr = pre_data.get('mispricing_candidates', [])
    if mispr:
        lines.append("Players producing far more than their ownership suggests:\n\n")
        lines.append("| Player | Cost | Own% | xGI/90 | xGI Rank | Own Rank | Gap | Fixture |\n")
        lines.append("|--------|------|------|--------|----------|----------|-----|---------|\n")
        for p in mispr:
            opp = ' *' if p.get('immediate_opportunity') else ''
            lines.append(f"| **{p['name']}** | £{p['cost']:.1f}m | {p['ownership']:.1f}% | "
                         f"{p['xgi_per_90']:.3f} | #{p['xgi_rank']} | #{p['own_rank']} | "
                         f"+{p['gap']} | {p['fixtures_str']}{opp} |\n")
        lines.append("\n")
    else:
        lines.append("No significant mispricing detected this week.\n\n")

    lines.append("## Key Takeaway\n")
    top_cap = captain_results[0] if captain_results else None
    if top_cap:
        cap_verdict = top_cap.get('verdict', '')
        pts_note = f" (scored {top_cap.get('actual_points', '?')} pts)" if 'actual_points' in top_cap else ''
        lines.append(f"Algorithm's top captain pick was **{top_cap['name']}**{pts_note}. "
                     f"Decision quality: {cap_verdict}.\n\n")

    if kj_sells:
        lines.append(f"**Watch list:** {', '.join(p['name'] for p in kj_sells)} — "
                     f"heavy outflows despite good metrics.\n\n")

    if mispr:
        opp = [p for p in mispr if p.get('immediate_opportunity')]
        if opp:
            lines.append(f"**Immediate opportunity:** {', '.join(p['name'] for p in opp[:3])} "
                         f"have favourable fixtures and are significantly underowned.\n\n")

    lines.append("---\n*Generated by weekly_fpl_intel.py*\n")

    with open(path, 'w') as f:
        f.writelines(lines)

    return path
