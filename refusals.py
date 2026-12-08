"""-refusals [team]: players who refuse to re-sign with their team (BBGM's "Refuses!").

Recreates BBGM's moodInfo.ts decision for every re-sign negotiation in the export:
  probWilling = 1 / (1 + exp(-0.7 * sumAndStuff)), sumAndStuff = mood components - 0.5 - value penalty
  (- 3 for AI teams); rand = frac(sin(seed) * 10000), seed = tid + pid + number of stat rows
  + last OVR + minutes in the last stat row; the player refuses when rand >= probWilling.
Rookies (drafted this season) never refuse, and neither do rookie-contract players when the league
has "rookies can refuse" off, or anyone when "players refuse to negotiate" is off. Players with
expiring contracts are free agents (tid -1) during re-signings, so like BBGM: anyone asking for the
minimum contract never refuses, and days spent as a free agent (max 30) add willingness (+1 per 3 days).
Mood components come from the bot's port of BBGM's moodComponents (player_commands).

-refusals declined [season] [team]: offers declined in -runresign (saved by -runresign).
"""
import math

import discord

import shared_info

serversList = shared_info.serversList

PHASE_DRAFT = 5
PHASE_RESIGN = 7
MAX_RESIGNING_VALUE_DIFF = 4


def _rand(seed):
    x = math.sin(seed) * 10000
    return x - math.floor(x)


def decision(p, team, export):
    """(refuses?, probability willing, mood sum) for player p re-signing with team."""
    import player_commands
    ga = export['gameAttributes']
    season, phase = ga['season'], ga['phase']
    if not ga.get('playersRefuseToNegotiate', True):
        return False, 1.0, None
    if PHASE_DRAFT <= phase <= PHASE_RESIGN and p.get('draft', {}).get('year') == season:
        return False, 1.0, None                       # rookie
    free_agent = p.get('tid') == -1          # expiring players are free agents during re-signings
    cd = p.get('contractDemand')
    ask = cd['amount'] if isinstance(cd, dict) and cd.get('amount') else p.get('contract', {}).get('amount')
    if free_agent and ask is not None and ask <= ga.get('minContract', 0):
        return False, 1.0, None                       # minimum-contract asks never refuse
    comps = player_commands._compute_mood_components(p, team, export)
    total = sum(comps.values())
    if comps.get('rookieContract', 0) > 0 and not ga.get('rookiesCanRefuse', True):
        return False, 1.0, total
    s = total - 0.5
    if free_agent:
        s += max(0, min(30, p.get('numDaysFreeAgent', 0) or 0)) / 3
    value_diff = (p.get('value', 65) - 65) / 2
    if phase == PHASE_RESIGN and value_diff > MAX_RESIGNING_VALUE_DIFF:
        value_diff = MAX_RESIGNING_VALUE_DIFF
    s -= math.sqrt(value_diff) if value_diff > 0 else value_diff
    if team['tid'] not in (ga.get('userTids') or []):
        s -= 3
    prob = 1 / (1 + math.exp(-0.7 * s))
    stats = p.get('stats') or []
    seed = team['tid'] + p['pid'] + len(stats) + p['ratings'][-1]['ovr'] + ((stats[-1].get('min') or 0) if stats else 0)
    return not (_rand(seed) < prob), prob, total


async def _declined(text, message, sid, export):
    season = export['gameAttributes']['season']
    team = None
    for w in text[2:]:
        if w.isdigit() and len(w) == 4:
            season = int(w)
        else:
            team = w.upper()
    rows = serversList[sid].get('refusals', {}).get(str(season), [])
    if team:
        rows = [r for r in rows if r.get('abbrev', '').upper() == team]
    lines = [f"**{r['name']}** ({r['abbrev']}, {r.get('ovr', '?')} OVR) — declined ${r['amount']}M/{r['years']} yrs "
             f"({r['chance']}% chance)" for r in sorted(rows, key=lambda r: r.get('abbrev', ''))]
    await message.channel.send(embed=discord.Embed(
        title=f"{season} offers declined in -runresign" + (f" — {team}" if team else ''),
        description='\n'.join(lines) or 'None saved.'))


def explain(p, team, export):
    """Every input to the decision, for -refusals check."""
    import player_commands
    ga = export['gameAttributes']
    lines = []
    cd = p.get('contractDemand')
    stats = p.get('stats') or []
    lines.append(f"tid in export: {p.get('tid')} · negotiating with: {team['abbrev']} (tid {team['tid']})")
    lines.append(f"contract: {p.get('contract')} · contractDemand: {cd} · minContract: {ga.get('minContract')}")
    lines.append(f"numDaysFreeAgent: {p.get('numDaysFreeAgent')} · value: {p.get('value')} · draft: {p.get('draft', {}).get('year')} "
                 f"round {p.get('draft', {}).get('round')} · latest contract type: {player_commands._latest_contract_type(p)}")
    lines.append(f"userTids: {ga.get('userTids')} · team is user team: {team['tid'] in (ga.get('userTids') or [])}")
    lines.append(f"playersRefuseToNegotiate: {ga.get('playersRefuseToNegotiate', 'missing')} · rookiesCanRefuse: "
                 f"{ga.get('rookiesCanRefuse', 'missing')} · difficulty: {ga.get('difficulty')}")
    comps = player_commands._compute_mood_components(p, team, export)
    diffs = player_commands._min_fraction_diffs(export)
    pt = diffs.get(p['pid'])
    lines.append(f"playing time data: {len(diffs)} qualifying players league-wide"
                 + (f" · his minutes vs similar players {pt[1]:+.3f} (stats team tid {pt[0]})" if pt else ' · none for him'))
    lines.append('components: ' + ', '.join(f"{k} {v:+.2f}" for k, v in comps.items() if abs(v) > 0.004)
                 + f" · total {sum(comps.values()):+.2f}")
    seedParts = (team['tid'], p['pid'], len(stats), p['ratings'][-1]['ovr'], (stats[-1].get('min') or 0) if stats else 0)
    seed = sum(seedParts)
    lines.append(f"seed: tid {seedParts[0]} + pid {seedParts[1]} + stat rows {seedParts[2]} + ovr {seedParts[3]} "
                 f"+ last-row min {seedParts[4]} = {seed} → rand {_rand(seed):.4f}")
    if stats:
        last = stats[-1]
        lines.append(f"last stat row: season {last.get('season')}, playoffs {last.get('playoffs')}, tid {last.get('tid')}, gp {last.get('gp')}")
    refuses, prob, _ = decision(p, team, export)
    lines.append(f"**willing chance {prob * 100:.2f}% → {'REFUSES' if refuses else 'negotiates'}**")
    return lines


async def process_text(text, message):
    sid = str(message.guild.id)
    export = shared_info.serverExports[sid]
    if len(text) > 1 and text[1].lower() == 'check':
        import basics
        pid = basics.find_match(' '.join(text[2:]), export, settings=serversList[sid])
        p = next((x for x in export['players'] if x['pid'] == pid), None)
        neg = next((n for n in export.get('negotiations', []) if p and n['pid'] == p['pid']), None)
        if p is None or neg is None:
            await message.channel.send('That player isn\'t in a re-sign negotiation.')
            return
        team = next(t for t in export['teams'] if t['tid'] == neg['tid'])
        await message.channel.send(embed=discord.Embed(
            title=f"Refusal check: {p['firstName']} {p['lastName']}", description='\n'.join(explain(p, team, export))[:4000]))
        return
    if len(text) > 1 and text[1].lower() == 'declined':
        await _declined(text, message, sid, export)
        return
    ga = export['gameAttributes']
    season = ga['season']
    only = text[1].upper() if len(text) > 1 else None
    teams = {t['tid']: t for t in export['teams']}
    byPid = {p['pid']: p for p in export['players']}

    if ga['phase'] != PHASE_RESIGN:
        await message.channel.send(embed=discord.Embed(
            title='Re-sign refusals', description='The export has to be in the re-sign phase.'))
        return

    rows = []
    for n in export.get('negotiations', []):
        if not n.get('resigning'):
            continue
        p, t = byPid.get(n['pid']), teams.get(n['tid'])
        if p is None or t is None or not p.get('ratings'):
            continue
        if only and t['abbrev'].upper() != only:
            continue
        try:
            refuses, prob, mood = decision(p, t, export)
        except Exception as e:
            print(f"refusal check failed for {p['pid']}: {e}")
            continue
        if refuses:
            rows.append((t['abbrev'], p, prob, mood))

    if not rows:
        await message.channel.send(embed=discord.Embed(
            title=f"{season} re-sign refusals" + (f" — {only}" if only else ''),
            description='Nobody refuses to re-sign.'))
        return
    rows.sort(key=lambda r: (r[0], -r[1]['ratings'][-1]['ovr']))
    lines = []
    for abbrev, p, prob, mood in rows:
        r = p['ratings'][-1]
        traits = ''.join(p.get('moodTraits') or [])
        lines.append(f"**{p['firstName']} {p['lastName']}** ({abbrev}, {r['ovr']}/{r['pot']}, "
                     f"{season - p['born']['year']}) — mood {round(mood) if mood is not None else '?'}"
                     f"{' ' + traits if traits else ''}, {round(prob * 100)}% willing")
    for i in range(0, len(lines), 20):
        await message.channel.send(embed=discord.Embed(
            title=f"{season} re-sign refusals" + (f" — {only}" if only else '') + (' (cont.)' if i else ''),
            description=(f"{len(rows)} player(s) refuse to re-sign with their team (BBGM's \"Refuses!\").\n\n" if i == 0 else '')
            + '\n'.join(lines[i:i + 20])))
