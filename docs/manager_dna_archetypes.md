# Manager DNA — Archetype Naming & Marketing Copy

The eight Manager DNA archetypes, with the canonical names used **both** in-app and
in marketing. The names below are the single source of truth — they must match
`ARCHETYPE_DISPLAY` / `ARCHETYPES` in `services/manager_dna.py`. The DB keys never
change (FPL recycles nothing here, but profiles are stored by key), so renames are
display-only.

## The eight archetypes

| Key (DB) | Name | Tagline | One-line description |
|---|---|---|---|
| `contrarian` | **The Maverick** | Zig when others zag | Backs differentials and brave captains to climb fast (or fall hard). |
| `template_follower` | **The Loyalist** | Trusts the crowd, hates regret | Owns every must-have and rides the popular captain. Never misses the haul. |
| `set_and_forget` | **The Set-and-Forgetter** | Sets it once, somehow thrives | Picks a squad, disappears, and still finishes near the top. |
| `aggressive_trader` | **The Tinkerman** | Three transfers and a -8 by Friday | Can't leave the team alone, taking hit after hit chasing the perfect XI. |
| `form_chaser` | **The Heat-Seeker** | Rides the hot hand | Buys whoever hauled last week, every week. |
| `fixture_trader` | **The Strategist** | Plays the fixture ticker | Rotates the squad around the green runs, three gameweeks ahead. |
| `reactive_manager` | **The Knee-Jerk** | Reacts to last week | Red arrow Saturday, panic transfer Sunday. |
| `balanced` | **The All-Rounder** | No single tell, no single weakness | A measured mix of every style. *(Classifier default fallback — the most common result.)* |

## Social copy — "Which manager type are you?"

> Every FPL manager has a type. Which one are you?
>
> 🧬 The Maverick — chases differentials, lives and dies by the brave captain
> 🧬 The Loyalist — owns every must-have, never the one who misses the haul
> 🧬 The Set-and-Forgetter — picks a squad, disappears, somehow finishes top 100k
> 🧬 The Tinkerman — three transfers and a -8 by Friday
>
> …and 4 more hiding in your transfer history.
>
> Find your Manager DNA → fanap.sbs
> Drop your archetype in the replies 👇

### Notes for whoever runs the account
- The tweet shows 4 of 8 to stay punchy; the "…and 4 more" line stops the
  Heat-Seeker / Strategist / Knee-Jerk / All-Rounder crowd feeling left out.
- **The All-Rounder is the default fallback** in `_classify_archetype`, so a large
  share of users who take the quiz will land there — keep the reveal flattering.
- Reveal must match the hook: a user teased "The Maverick" sees "The Maverick" in
  the app, not "Contrarian". Don't reintroduce the old internal labels in copy.
