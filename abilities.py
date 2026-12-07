"""Player abilities tied to BBGM watch-list flags.

Longevity merchant (blue flag): until a player turns 36, no rating can drop more than 2 in progs.
  -longevity [force]     run right after progs (mods): any rating of a longevity merchant aged 35 or
                         younger that dropped more than 2 since last season is set back to (last season - 2).
                         Once per season; saves the export (then -updateexport and import into BBGM).
  -longevityflag N       set which flag number is the blue flag (mods). -flags shows the numbers in use.
"""
import discord

import shared_info

serversList = shared_info.serversList

MAX_DROP = 2
MAX_AGE = 35          # the ability stops working once a player is 36
RATINGS = ['stre', 'spd', 'jmp', 'endu', 'ins', 'dnk', 'ft', 'fg', 'tp', 'oiq', 'diq', 'drb', 'pss', 'reb']


def longevity_flag(sid):
    return serversList.get(str(sid), {}).get('longevityflag')


def _rating(p, season):
    for r in reversed(p.get('ratings', []) or []):
        if r.get('season') == season:
            return r
    return None


def protect(p, season):
    """Restore drops bigger than MAX_DROP. Returns list of (rating, before, after) or []."""
    cur = _rating(p, season)
    prev = _rating(p, season - 1)
    if cur is None or prev is None or cur is prev:
        return []
    changes = []
    for k in RATINGS:
        if k in cur and k in prev and prev[k] - cur[k] > MAX_DROP:
            new = prev[k] - MAX_DROP
            changes.append((k, cur[k], new))
            cur[k] = new
    return changes


async def process_text(text, message):
    sid = str(message.guild.id)
    export = shared_info.serverExports[sid]
    season = export['gameAttributes']['season']
    cmd = text[0].lower()

    if cmd == 'longevityflag':
        if len(text) < 2:
            f = longevity_flag(sid)
            await message.channel.send(f"Longevity merchant flag is {f if f is not None else 'not set'}. "
                                       f"Set it with `-longevityflag [number]` (see `-flags`).")
            return
        serversList[sid]['longevityflag'] = text[1]
        import basics
        await basics.save_db(serversList)
        await message.channel.send(f"Longevity merchants = players with flag **{text[1]}**.")
        return

    # -longevity
    flag = longevity_flag(sid)
    if flag is None:
        await message.channel.send('Set the blue flag number first: `-flags`, then `-longevityflag [number]`.')
        return
    done = serversList[sid].setdefault('longevitydone', [])
    if season in done and not (len(text) > 1 and text[1].lower() == 'force'):
        await message.channel.send(f"Longevity was already applied for {season}. Use `-longevity force` to run it again.")
        return

    import player_commands
    lines = []
    skipped_age = []
    no_prev = 0
    for p in export['players']:
        if p['tid'] < -1 or str(p.get('watch')) != str(flag) or not p.get('watch'):
            continue
        name = f"{p['firstName']} {p['lastName']}"
        age = season - p.get('born', {}).get('year', season)
        if age > MAX_AGE:
            skipped_age.append(f"{name} ({age})")
            continue
        if _rating(p, season) is None or _rating(p, season - 1) is None:
            no_prev += 1
            continue
        r = _rating(p, season)
        old_ovr = r['ovr']
        changes = protect(p, season)
        if not changes:
            continue
        r['ovr'] = player_commands.ovr(r)
        r['pot'] = max(r.get('pot', r['ovr']), r['ovr'])
        r['skills'] = player_commands.skills_from_comp(player_commands.calccompsingle(r, True))
        lines.append(f"**{name}** ({age}): " + ', '.join(f"{k} {b}→{a}" for k, b, a in changes)
                     + (f" · OVR {old_ovr}→{r['ovr']}" if r['ovr'] != old_ovr else ''))

    if season not in done:
        done.append(season)
    import basics
    await basics.save_db(serversList)
    desc = f"Blue flag (flag {flag}) players aged {MAX_AGE} or younger: ratings that dropped more than {MAX_DROP} were set back."
    if lines:
        from data_dir import data_path
        await basics.save_db(export, data_path(f"exports/{sid}-export.json"))
        desc += '\nSaved. Run -updateexport and import the new export into BBGM.'
    else:
        lines = ['Nobody lost more than 2 in any rating.']
    if skipped_age:
        lines.append('\n*36+ (ability no longer works):* ' + ', '.join(skipped_age))
    if no_prev:
        lines.append(f"\n⚠️ {no_prev} player(s) had no ratings for both {season - 1} and {season}. Run this right after progs.")
    for i in range(0, len(lines), 15):
        e = discord.Embed(title=f"{season} longevity merchants" + (' (cont.)' if i else ''),
                          description=(desc + '\n\n' if i == 0 else '') + '\n'.join(lines[i:i + 15]))
        await message.channel.send(embed=e)
