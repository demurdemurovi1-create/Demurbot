"""All-League salary rule for re-signings.

Players who made an All-League team this season or last season (in the 2044 re-sign phase:
2044 or 2043) have their re-sign price changed. It's applied to the FINAL price, after the
bot's mood markup:
  1st Team: x1.5, at least $30M
  2nd Team: x1.25, at least $20M
  3rd Team: no multiplier, at least $10M
  The result is capped at the max contract ($40M).
  Supermax: a 1st or 2nd Team player whose price is already at the max qualifies for $45M.
  The bot keeps his ask at the max and flags him; mods set the $45M contract in BBGM.
If a player made more than one team, the best one counts.

Turned on/off per server with -multiplier on/off (stored as serversList[sid]['almultiplier']).
"""
import discord

import shared_info
import pull_info

serversList = shared_info.serversList

MULTIPLIER = {1: 1.5, 2: 1.25, 3: 1.0}
FLOOR = {1: 30000, 2: 20000, 3: 10000}       # thousands
SUPERMAX = 45000
TEAM_NAME = {1: '1st Team', 2: '2nd Team', 3: '3rd Team'}
_TYPES = {'First Team All-League': 1, 'Second Team All-League': 2, 'Third Team All-League': 3}
PHASE_RESIGN = 7

# pid -> {'before', 'after', 'tier', 'supermax'} from the last price calculation (for -multiplier)
last = {}


def enabled(serverId):
    return str(serversList.get(str(serverId), {}).get('almultiplier', 'off')).lower() == 'on'


def is_cap(p):
    """CAPs are the players on BBGM's watch list (star icon)."""
    w = p.get('watch')
    return bool(w) and w is not False


def tier(p, season):
    """Best All-League team (1, 2 or 3) in this season or last season, or None."""
    best = None
    for a in p.get('awards', []) or []:
        if a.get('season') in (season, season - 1):
            t = _TYPES.get(pull_info.award_type(a))
            if t and (best is None or t < best):
                best = t
    return best


def adjust(price, t, max_contract):
    """(new price, supermax?) for one price in thousands."""
    if t in (1, 2) and price >= max_contract:
        return max_contract, True
    new = max(price * MULTIPLIER[t], FLOOR[t])
    return round(min(new, max_contract), -1), False


def apply_to_prices(export, serverId, playerId, final, prices):
    """Called at the end of free_agency_runner.resign_prices. Returns (final, prices)."""
    if not enabled(serverId):
        return final, prices
    season = export['gameAttributes']['season']
    p = next((x for x in export['players'] if x['pid'] == playerId), None)
    if p is None:
        return final, prices
    t = tier(p, season)
    if t is None:
        last.pop(playerId, None)
        return final, prices
    mx = export['gameAttributes']['maxContract']
    before = final[0]
    after, supermax = adjust(before, t, mx)
    newPrices = {}
    for years, price in prices.items():
        newPrices[years] = adjust(price, t, mx)[0]
    last[playerId] = {'before': before, 'after': after, 'tier': t, 'supermax': supermax}
    return [after, final[1]], newPrices


async def process_text(text, message):
    sid = str(message.guild.id)
    export = shared_info.serverExports[sid]
    ga = export['gameAttributes']
    season = ga['season']
    isMod = bool(getattr(getattr(message.author, 'guild_permissions', None), 'manage_messages', False))
    embed = discord.Embed(title='All-League salary multiplier', color=pull_info.tgeneric(-1)['color'])

    if len(text) > 1 and text[1].lower() in ('on', 'off'):
        if not isMod:
            embed.add_field(name='Mods only', value='Only mods can turn the multiplier on or off.')
        else:
            serversList[sid]['almultiplier'] = text[1].lower()
            import basics
            await basics.save_db(serversList)
            embed.add_field(name=text[1].upper(), value=(
                'Re-sign prices for All-League players now use the multiplier.' if text[1].lower() == 'on'
                else 'Re-sign prices are back to normal.'), inline=False)
        embed.set_footer(text=shared_info.embedFooter(message.guild))
        await message.channel.send(embed=embed)
        return

    state = 'ON' if enabled(sid) else 'OFF'
    embed.description = (f"**{state}** · counts {season - 1} and {season} All-League teams\n"
                         f"1st Team ×1.5 (min $30M) · 2nd Team ×1.25 (min $20M) · 3rd Team min $10M · "
                         f"max ${ga['maxContract'] / 1000:g}M · supermax ${SUPERMAX / 1000:g}M")

    # All-League players and CAPs (BBGM watch list) up for re-signing
    resigning = {n['pid']: n['tid'] for n in export.get('negotiations', []) if n.get('resigning')}
    players = [p for p in export['players'] if p['pid'] in resigning and (tier(p, season) or is_cap(p))]
    if ga['phase'] != PHASE_RESIGN or not players:
        embed.add_field(name='Nobody right now', value=(
            'This works in the re-sign phase. ' if ga['phase'] != PHASE_RESIGN else '') +
            'It lists All-League players and CAPs re-signing with their team.', inline=False)
        if not enabled(sid):
            embed.add_field(name='Turn on', value='Mods: `-multiplier on`', inline=False)
        embed.set_footer(text=shared_info.embedFooter(message.guild))
        await message.channel.send(embed=embed)
        return

    import free_agency_runner
    import fa_commands
    values = fa_commands.getvalues(export['players'], season, export)
    teams = {t['tid']: t['abbrev'] for t in export['teams']}
    lines = []
    caps = []
    supers = []
    for p in sorted(players, key=lambda x: tier(x, season) or 9):
        t = tier(p, season)
        prices = await free_agency_runner.resign_prices(p['pid'], resigning[p['pid']], export, sid, values)
        name = f"{p['firstName']} {p['lastName']}"
        team = teams.get(resigning[p['pid']], '?')
        tag = ' 🧢 CAP' if is_cap(p) else ''
        info = last.get(p['pid'])
        ovr = p['ratings'][-1]['ovr'] if p.get('ratings') else '?'
        if t is None:
            caps.append(f"**{name}**{tag} ({team}, {ovr} OVR): asks ${prices['main'][0] / 1000:g}M")
            continue
        if enabled(sid) and info:
            line = (f"**{name}**{tag} ({team}, {TEAM_NAME[t]}): "
                    f"${info['before'] / 1000:g}M → **${info['after'] / 1000:g}M**")
            if info['supermax']:
                line += ' ⭐ SUPERMAX $45M'
                supers.append(name)
        else:
            line = (f"**{name}**{tag} ({team}, {TEAM_NAME[t]}): "
                    f"${prices['main'][0] / 1000:g}M now (multiplier is off)")
        lines.append(line)
    for i in range(0, len(lines), 10):
        embed.add_field(name='All-League' if i == 0 else '\u200b', value='\n'.join(lines[i:i + 10])[:1024], inline=False)
    for i in range(0, len(caps), 10):
        embed.add_field(name='Expiring CAPs' if i == 0 else '\u200b', value='\n'.join(caps[i:i + 10])[:1024], inline=False)
    if supers:
        embed.add_field(name='Supermax — mods', value=(
            ', '.join(supers) + f" qualify for ${SUPERMAX / 1000:g}M. The bot asks ${ga['maxContract'] / 1000:g}M; "
            f"set the ${SUPERMAX / 1000:g}M contract in BBGM after they re-sign."), inline=False)
    if not enabled(sid):
        embed.add_field(name='Turn on', value='Mods: `-multiplier on`', inline=False)
    embed.set_footer(text=shared_info.embedFooter(message.guild))
    await message.channel.send(embed=embed)
