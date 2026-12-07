"""Upgrade points (ups) calculator. Run right after progs.

  -ups [#channel] [team]   calculate ups. Reads the latest Game of the Day /summary leaderboard
                           in this channel (or the channel given).
  -linkplayer @user Player Name   link a Discord user to the BBGM player they play (mods)
  -unlinkplayer @user              remove a link (mods)
  -playerlinks                     list links
  -flags                           which BBGM watch-list flag numbers are in use, with example players
  -gymratflag N                    set the flag number that marks gym rats (mods)
  -twinsflag N                     set the flag number that marks twins (mods). A user can be linked to
                                   2 twins; each gets the user's full GOTD ups.

Who gets ups: players on BBGM's watch list (the star icon).
Player ups = base (by OVR) + award ups + regression ups + the player's own GOTD ups.
  OVR under 70: base 65-69 +3, 60-64 +5, 55-59 +10, 50-54 +12, 45-49 +15, 40-44 +20, under 40 +25
  OVR 70+: no base, and the total is cut to 75% (70-74), 50% (75-79) or 25% (80+), rounded up
  Awards (last season), 1 up each: MVP, any All-League team, DPOY, 1st Team All-Defensive,
    All-Star, Finals MVP, championship, 6MOY, MIP, ROY, All-Rookie (1st) team, each stat title
  Regression: +1 per OVR lost in progs, unless the player is 30+
Gym rats (players with the green flag in BBGM) get double GOTD ups. BBGM stores flags as numbers,
so a mod picks which number is green once with -gymratflag N (-flags shows the numbers in use).
Team ups = the GM's GOTD ups.
GOTD: a GOTD leaderboard user who is a GM gives ups to their team; a user linked to (or named
after) a BBGM player gives ups to that player. Someone can be both.
"""
import math
import re

import discord

import shared_info
import pull_info

serversList = shared_info.serversList

BASE = [(65, 3), (60, 5), (55, 10), (50, 12), (45, 15), (40, 20), (-999, 25)]   # for OVR under 70
TAX = [(80, 0.25), (75, 0.50), (70, 0.75)]                                      # share kept
REGRESSION_MAX_AGE = 29


# ------------------------------------------------------------------ rules
def base_ups(ovr):
    if ovr >= 70:
        return 0
    for low, ups in BASE:
        if ovr >= low:
            return ups
    return 25


def kept_share(ovr):
    for low, share in TAX:
        if ovr >= low:
            return share
    return 1.0


def award_ups(p, season):
    """List of award labels worth 1 up each, from `season`."""
    out = []
    for a in p.get('awards', []) or []:
        if a.get('season') != season:
            continue
        label = pull_info.award_type(a)
        if not label:
            continue
        l = label.lower()
        if (l in ('most valuable player', 'mvp') or 'all-league' in l
                or l in ('defensive player of the year', 'dpoy') or l == 'first team all-defensive'
                or l == 'all-star' or l == 'finals mvp' or l == 'won championship'
                or l in ('sixth man of the year', 'smoy') or l in ('most improved player', 'mip')
                or l in ('rookie of the year', 'roy') or l in ('all-rookie team', 'first team all-rookie')
                or l.endswith('leader')):
            out.append(label)
    return out


def rating_for(p, season):
    for r in reversed(p.get('ratings', []) or []):
        if r.get('season') == season:
            return r
    return None


def player_ups(p, season, gotd=0, gymrat=False):
    """Returns dict with the breakdown, or None if the player has no ratings this season.
    Gym rats get double GOTD ups."""
    if gymrat:
        gotd *= 2
    cur = rating_for(p, season)
    if cur is None:
        return None
    prev = rating_for(p, season - 1)
    ovr = cur['ovr']
    age = season - p.get('born', {}).get('year', season)
    base = base_ups(ovr)
    awards = award_ups(p, season - 1)
    regress = 0
    if prev is not None and prev['ovr'] > ovr and age <= REGRESSION_MAX_AGE:
        regress = prev['ovr'] - ovr
    subtotal = base + len(awards) + regress + gotd
    share = kept_share(ovr)
    total = math.ceil(subtotal * share - 1e-9) if share < 1 else subtotal
    return {'ovr': ovr, 'prev': prev['ovr'] if prev else None, 'age': age, 'base': base, 'awards': awards,
            'regress': regress, 'gotd': gotd, 'gymrat': gymrat, 'subtotal': subtotal, 'share': share, 'total': total}


def watched(p):
    w = p.get('watch')
    return bool(w) and w is not False


def gymrat_flag(sid):
    return serversList.get(str(sid), {}).get('gymratflag')


def is_gymrat(p, sid):
    f = gymrat_flag(sid)
    return f is not None and watched(p) and str(p.get('watch')) == str(f)


# ------------------------------------------------------------------ GOTD
GOTD_LINE = re.compile(r"<@!?(\d+)>.*?(\d+)\s*Ups?", re.IGNORECASE)


async def find_gotd(channel, limit=100):
    """Latest GOTD leaderboard in the channel: {user id: ups}, and the message."""
    async for m in channel.history(limit=limit):
        if not m.author.bot or not m.embeds:
            continue
        for e in m.embeds:
            title = (e.title or '') + ' ' + (e.author.name if e.author else '')
            if 'leaderboard' not in title.lower():
                continue
            text = (e.description or '') + '\n' + '\n'.join(f"{f.name}\n{f.value}" for f in e.fields)
            found = {}
            for line in text.split('\n'):
                mm = GOTD_LINE.search(line)
                if mm:
                    found[mm.group(1)] = found.get(mm.group(1), 0) + int(mm.group(2))
            if found:
                return found, m
    return {}, None


async def _member_names(guild, uid):
    m = guild.get_member(int(uid))
    if m is None:
        try:
            m = await guild.fetch_member(int(uid))
        except Exception:
            return []
    return [n for n in {m.display_name, getattr(m, 'global_name', None), m.name} if n]


def _match_player(names, players):
    """BBGM player whose full name appears in one of the user's names (longest match wins)."""
    found = _match_all(names, players)
    return max(found, key=lambda pf: len(pf[1]))[0] if found else None


def _match_all(names, players):
    """Every (player, name) whose full name appears in one of the user's names."""
    found = {}
    for n in names:
        low = n.lower()
        for p in players:
            full = f"{p.get('firstName', '')} {p.get('lastName', '')}".strip().lower()
            if len(full) >= 5 and full in low:
                found[p['pid']] = (p, full)
    return list(found.values())


def auto_pids(names, players, sid):
    """Players a GOTD user plays, matched by name. Twins (both with the twins flag) give 2."""
    found = _match_all(names, players)
    if not found:
        return []
    twins = [p for p, _ in found if is_twins(p, sid)]
    if len(twins) >= 2:
        return [p['pid'] for p in twins[:MAX_TWINS]]
    return [max(found, key=lambda pf: len(pf[1]))[0]['pid']]


# ------------------------------------------------------------------ commands
MAX_TWINS = 2


def twins_flag(sid):
    return serversList.get(str(sid), {}).get('twinsflag')


def is_twins(p, sid):
    f = twins_flag(sid)
    return f is not None and watched(p) and str(p.get('watch')) == str(f)


def _links(sid):
    return serversList[sid].setdefault('playerlinks', {})


def linked_pids(sid, uid):
    """Players linked to a user, as a list (old saves stored a single pid)."""
    v = _links(sid).get(uid)
    if v is None:
        return []
    return list(v) if isinstance(v, list) else [v]


def _user_id(word):
    w = str(word)
    for x in ['<@!', '<@', '>']:
        w = w.replace(x, '')
    return w if w.isdigit() else None


async def _send(channel, title, lines, desc=None, color=None, per=15):
    if not lines:
        lines = ['*none*']
    chunks = [lines[i:i + per] for i in range(0, len(lines), per)]
    for i, ch in enumerate(chunks):
        e = discord.Embed(title=title if i == 0 else f"{title} (cont.)", color=color or 0x5865F2,
                          description=(desc + '\n\n' if desc and i == 0 else '') + '\n'.join(ch))
        await channel.send(embed=e)


async def process_text(text, message):
    sid = str(message.guild.id)
    export = shared_info.serverExports[sid]
    ga = export['gameAttributes']
    season = ga['season']
    cmd = text[0].lower()
    isMod = bool(getattr(getattr(message.author, 'guild_permissions', None), 'manage_messages', False))
    players = [p for p in export['players'] if p['tid'] >= -1]
    byPid = {p['pid']: p for p in export['players']}
    teams = {t['tid']: t for t in export['teams']}

    if cmd in ('linkplayer', 'unlinkplayer'):
        if not isMod:
            await message.channel.send('Only mods can link players.')
            return
        uid = _user_id(text[1]) if len(text) > 1 else None
        if uid is None:
            await message.channel.send('Format: `-linkplayer @user Player Name` or `-unlinkplayer @user`')
            return
        import basics
        name = ' '.join(text[2:]).lower()
        if cmd == 'unlinkplayer':
            if name:
                keep = [pid for pid in linked_pids(sid, uid)
                        if pid not in byPid or f"{byPid[pid]['firstName']} {byPid[pid]['lastName']}".lower() != name]
                if keep:
                    _links(sid)[uid] = keep
                else:
                    _links(sid).pop(uid, None)
            else:
                _links(sid).pop(uid, None)
            await basics.save_db(serversList)
            await message.channel.send(f"Unlinked <@{uid}>" + (f" from {' '.join(text[2:])}." if name else '.'))
            return
        match = [p for p in players if f"{p['firstName']} {p['lastName']}".lower() == name]
        if not match:
            await message.channel.send(f"No active player named `{' '.join(text[2:])}`.")
            return
        new = match[0]
        current = [byPid[pid] for pid in linked_pids(sid, uid) if pid in byPid and pid != new['pid']]
        if current and is_twins(new, sid) and all(is_twins(p, sid) for p in current) and len(current) < MAX_TWINS:
            pids = [p['pid'] for p in current] + [new['pid']]
            note = ' (twins: both get full GOTD ups)'
        else:
            pids = [new['pid']]
            note = ''
            if current:
                why = (f"a user can have at most {MAX_TWINS} twins" if len(current) >= MAX_TWINS
                       else 'only twins-flag players can share a user')
                note = (' (replaced ' + ', '.join(f"{p['firstName']} {p['lastName']}" for p in current) + f" — {why})")
        _links(sid)[uid] = pids
        await basics.save_db(serversList)
        names_ = ' + '.join(f"**{byPid[pid]['firstName']} {byPid[pid]['lastName']}**" for pid in pids)
        await message.channel.send(f"Linked <@{uid}> → {names_}{note}.")
        return

    if cmd == 'twinsflag':
        if len(text) < 2:
            await message.channel.send(f"Twins flag is {twins_flag(sid) if twins_flag(sid) is not None else 'not set'}. "
                                       f"Set it with `-twinsflag [number]` (see `-flags`).")
            return
        if not isMod:
            await message.channel.send('Only mods can set the twins flag.')
            return
        serversList[sid]['twinsflag'] = text[1]
        import basics
        await basics.save_db(serversList)
        await message.channel.send(f"Twins = players with flag **{text[1]}**. A user can be linked to 2 twins, "
                                   f"and each gets the user's full GOTD ups.")
        return

    if cmd == 'flags':
        counts = {}
        for p in players:
            if watched(p):
                counts.setdefault(str(p['watch']), []).append(f"{p['firstName']} {p['lastName']}")
        cur = gymrat_flag(sid)
        lon = serversList[sid].get('longevityflag')
        tw = twins_flag(sid)
        lines = [f"**Flag {v}**{' 🏋️ gym rats' if cur is not None and str(cur) == v else ''}"
                 f"{' ⏳ longevity' if lon is not None and str(lon) == v else ''}"
                 f"{' 👯 twins' if tw is not None and str(tw) == v else ''}: {len(names)} players — "
                 + ', '.join(names[:5]) + (' …' if len(names) > 5 else '') for v, names in sorted(counts.items())]
        await _send(message.channel, 'Watch-list flags', lines,
                    desc='BBGM saves each flag color as a number. Find the number whose players have the green flag, '
                         'then a mod runs `-gymratflag [number]`. Same for blue: `-longevityflag [number]`, and twins: `-twinsflag [number]`.')
        return

    if cmd == 'gymratflag':
        if len(text) < 2:
            await message.channel.send(f"Gym rat flag is {gymrat_flag(sid) if gymrat_flag(sid) is not None else 'not set'}. "
                                       f"Set it with `-gymratflag [number]` (see `-flags`).")
            return
        if not isMod:
            await message.channel.send('Only mods can set the gym rat flag.')
            return
        serversList[sid]['gymratflag'] = text[1]
        import basics
        await basics.save_db(serversList)
        await message.channel.send(f"Gym rats = players with flag **{text[1]}**. They get double GOTD ups in `-ups`.")
        return

    if cmd == 'playerlinks':
        lines = []
        for u in _links(sid):
            ps_ = [byPid[pid] for pid in linked_pids(sid, u) if pid in byPid]
            if ps_:
                lines.append(f"<@{u}> → " + ' + '.join(f"{p['firstName']} {p['lastName']}" + (' 👯' if is_twins(p, sid) else '')
                                                      for p in ps_))
        await _send(message.channel, 'Player links', lines, desc='Discord users linked to the BBGM player they play.')
        return

    # ---- -ups
    channel = message.channel_mentions[0] if message.channel_mentions else message.channel
    onlyTeam = None
    for w in text[1:]:
        for t in export['teams']:
            if t['abbrev'].upper() == w.upper():
                onlyTeam = t['tid']

    progress = await message.channel.send('Calculating ups...')
    gotd, gotdMsg = await find_gotd(channel)
    teamlist = serversList[sid].get('teamlist', {})
    links = _links(sid)
    teamGotd = {}
    playerGotd = {}
    unmatched = []
    for uid, n in gotd.items():
        used = False
        if uid in teamlist:
            teamGotd[teamlist[uid]] = teamGotd.get(teamlist[uid], 0) + n
            used = True
        pids = linked_pids(sid, uid) or auto_pids(await _member_names(message.guild, uid), players, sid)
        for pid in pids:
            playerGotd[pid] = playerGotd.get(pid, 0) + n      # twins: each gets the full amount
            used = True
        if not used:
            unmatched.append(f"<@{uid}> ({n})")

    rows = []
    notWatched = []
    for p in players:
        if onlyTeam is not None and p['tid'] != onlyTeam:
            continue
        if not watched(p):
            if p['pid'] in playerGotd:
                notWatched.append(f"{p['firstName']} {p['lastName']} ({playerGotd[p['pid']]} GOTD)")
            continue
        u = player_ups(p, season, playerGotd.get(p['pid'], 0), is_gymrat(p, sid))
        if u is None:
            continue
        rows.append((p, u))
    rows.sort(key=lambda r: (teams.get(r[0]['tid'], {}).get('abbrev', 'FA'), -r[1]['total']))

    lines = []
    for p, u in rows:
        parts = []
        if u['base']:
            parts.append(f"base {u['base']}")
        if u['awards']:
            parts.append(f"awards {len(u['awards'])}")
        if u['regress']:
            parts.append(f"regression {u['regress']} ({u['prev']}→{u['ovr']})")
        if u['gotd']:
            parts.append(f"GOTD {u['gotd'] // 2}×2" if u['gymrat'] else f"GOTD {u['gotd']}")
        calc = ' + '.join(parts) or '0'
        if u['share'] < 1:
            calc += f" = {u['subtotal']} × {int(u['share'] * 100)}%"
        abbrev = teams[p['tid']]['abbrev'] if p['tid'] in teams else 'FA'
        lines.append(f"**{p['firstName']} {p['lastName']}**{' 🏋️' if u['gymrat'] else ''}{' 👯' if is_twins(p, sid) else ''} ({abbrev}, {u['ovr']} OVR, {u['age']}): "
                     f"**{u['total']} ups** — {calc}")
    try:
        await progress.delete()
    except Exception:
        pass

    desc = (f"{season} · awards from {season - 1} · watch-list players only\n"
            + (f"GOTD from [this leaderboard]({gotdMsg.jump_url})" if gotdMsg else
               f"⚠️ No GOTD leaderboard found in {channel.mention} — run `/summary` there first. GOTD counted as 0."))
    if gymrat_flag(sid) is None:
        desc += '\n⚠️ Gym rat flag not set, so nobody gets double GOTD. Mods: `-flags`, then `-gymratflag [number]`.'
    if not any(rating_for(p, season) for p in players[:50]):
        desc += '\n⚠️ No ratings for this season yet — run this right after progs.'
    await _send(message.channel, 'Player ups', lines, desc=desc)

    if onlyTeam is None or onlyTeam in teamGotd:
        tl = [f"**{teams[tid]['abbrev']}** {n} ups" for tid, n in sorted(teamGotd.items(), key=lambda kv: -kv[1])
              if tid in teams and (onlyTeam is None or tid == onlyTeam)]
        await _send(message.channel, 'Team ups (GM GOTD)', tl, per=30)
    extra = []
    if unmatched and onlyTeam is None:
        extra.append('**GOTD users not matched to a GM or player** (use `-linkplayer @user Player Name`):\n' + ', '.join(unmatched))
    if notWatched:
        extra.append('**Linked players not on the watch list** (no ups):\n' + ', '.join(notWatched))
    if extra:
        await message.channel.send(embed=discord.Embed(title='Check these', description='\n\n'.join(extra)[:4000]))
