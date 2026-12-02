"""GM BP calculator: -bp shows every team's BP, -bp CHI shows one team's breakdown.

Each team starts with 6 BP.
Results (from the last completed season):
  +1 made the 2nd round of the playoffs (won at least one round)
  +1 has that season's Rookie of the Year on the roster now
  -1 missed the playoffs
  -1 bottom 3 record in the league
Payroll (this season; meant to be run after the first month is simmed). Penalties stack:
  -1 over $152M, -1 more over $160M, -2 more over the $165M apron, -1 more over $175M
  -1 under the $100M minimum payroll
Payroll is BBGM payroll: players on the roster plus dead money from released players.
"""
import discord

import shared_info
import pull_info

serversList = shared_info.serversList

BASE_BP = 6
# (over this many $M, BP change, label) - each one that applies is added
PAYROLL_PENALTIES = [
    (152, -1, 'over $152M'),
    (160, -1, 'over $160M'),
    (165, -2, 'over the $165M apron'),
    (175, -1, 'over $175M'),
]
MIN_PAYROLL = 100            # $M, under this: -1
PHASE_PLAYOFFS = 3
PHASE_DRAFT_LOTTERY = 4       # from here on the current season's results are final


def _seasons(export):
    """(season whose results count, season whose payroll counts)."""
    ga = export['gameAttributes']
    season = ga['season']
    if ga['phase'] >= PHASE_DRAFT_LOTTERY:
        # offseason: the season that just finished is the "previous season"; payroll is next season's
        return season, season + 1
    return season - 1, season


def _row(team, season):
    for s in team.get('seasons', []) or []:
        if s.get('season') == season:
            return s
    return None


def _payroll(export, tid, season):
    total = 0
    for p in export['players']:
        if p['tid'] == tid and p.get('contract', {}).get('exp', -1) >= season:
            total += p['contract']['amount']
    for r in export.get('releasedPlayers', []) or []:
        if r.get('tid') == tid and r.get('contract', {}).get('exp', -1) >= season:
            total += r['contract']['amount']
    return total / 1000          # $M


def _roty_tid(export, season):
    for p in export['players']:
        for a in p.get('awards', []) or []:
            if a.get('season') == season and pull_info.award_type(a) == 'Rookie of the Year':
                return p['tid'], f"{p['firstName']} {p['lastName']}"
    return None, None


def calculate(export):
    """Returns (results season, payroll season, {tid: {'bp', 'items': [(change, label)], 'payroll'}})."""
    rseason, pseason = _seasons(export)
    teams = [t for t in export['teams'] if not t.get('disabled', False)]

    # bottom 3 by win % (ties at the cutoff all count)
    recs = []
    for t in teams:
        s = _row(t, rseason)
        if s is None:
            continue
        gp = s.get('won', 0) + s.get('lost', 0) + s.get('tied', 0) + s.get('otl', 0)
        if gp:
            recs.append(((s.get('won', 0) + 0.5 * s.get('tied', 0)) / gp, t['tid']))
    recs.sort()
    bottom = set()
    if len(recs) >= 3:
        cutoff = recs[2][0]
        bottom = {tid for pct, tid in recs if pct <= cutoff}

    roty_tid, roty_name = _roty_tid(export, rseason)

    out = {}
    for t in teams:
        items = []
        s = _row(t, rseason)
        if s is not None:
            rounds = s.get('playoffRoundsWon', -1)
            if isinstance(rounds, int) and rounds >= 1:
                items.append((+1, 'made the 2nd round'))
            if not isinstance(rounds, int) or rounds < 0:
                items.append((-1, 'missed the playoffs'))
        if t['tid'] == roty_tid:
            items.append((+1, f"ROTY ({roty_name})"))
        if t['tid'] in bottom:
            items.append((-1, 'bottom 3 record'))
        pay = _payroll(export, t['tid'], pseason)
        for line, change, label in PAYROLL_PENALTIES:
            if pay > line:
                items.append((change, label))
        if pay < MIN_PAYROLL:
            items.append((-1, f"under ${MIN_PAYROLL}M minimum"))
        out[t['tid']] = {'bp': BASE_BP + sum(c for c, _ in items), 'items': items, 'payroll': pay}
    return rseason, pseason, out


def _fmt_items(items):
    return ', '.join(f"{'+' if c > 0 else ''}{c} {label}" for c, label in items) or 'no changes'


async def process_text(text, message):
    sid = str(message.guild.id)
    export = shared_info.serverExports[sid]
    rseason, pseason, result = calculate(export)
    gms = {}
    for uid, tid in serversList[sid].get('teamlist', {}).items():
        gms.setdefault(tid, []).append(uid)
    byAbbrev = {t['abbrev'].upper(): t for t in export['teams'] if not t.get('disabled', False)}
    teamsById = {t['tid']: t for t in export['teams']}

    embed = discord.Embed(title='GM BP', color=pull_info.tgeneric(-1)['color'],
                          description=f"Results from the {rseason} season · payroll for {pseason} · base {BASE_BP} BP")

    if len(text) > 1:
        t = byAbbrev.get(text[1].upper())
        if t is None:
            embed.add_field(name='Unknown team', value=f"No team `{text[1]}`. Use `-bp` for every team or `-bp CHI`.")
        else:
            r = result[t['tid']]
            gm = ', '.join(f"<@{u}>" for u in gms.get(t['tid'], [])) or '*no GM*'
            embed.title = f"{t['region']} {t['name']}: {r['bp']} BP"
            embed.add_field(name='GM', value=gm, inline=True)
            embed.add_field(name=f'{pseason} payroll', value=f"${r['payroll']:.2f}M", inline=True)
            lines = [f"Base: {BASE_BP}"] + [f"{'+' if c > 0 else ''}{c} — {label}" for c, label in r['items']]
            lines.append(f"**Total: {r['bp']} BP**")
            embed.add_field(name='Breakdown', value='\n'.join(lines), inline=False)
    else:
        rows = sorted(result.items(), key=lambda kv: (-kv[1]['bp'], teamsById[kv[0]]['abbrev']))
        lines = [f"**{teamsById[tid]['abbrev']}** {r['bp']} BP — {_fmt_items(r['items'])}" for tid, r in rows]
        for i in range(0, len(lines), 10):
            embed.add_field(name='​', value='\n'.join(lines[i:i + 10])[:1024], inline=False)
        embed.add_field(name='​', value='`-bp [team]` for one team\'s full breakdown and payroll.', inline=False)

    embed.set_footer(text=shared_info.embedFooter(message.guild))
    await message.channel.send(embed=embed)
