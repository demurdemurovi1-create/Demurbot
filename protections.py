"""Draft-pick protections.

Added in the trade text: "2045 1st top 10 protected", "2045 1st (top-10)", "2045 1st lottery protected"
(lottery = top 14). Saved when the trade goes through, in serversList[sid]['pickprotections'][dpid].
Applied automatically once the draft order is set (a pick number appears in the export, e.g. after
the lottery): if the pick lands inside the protection it goes back to the original team and the
other team gets nothing; otherwise it conveys. Each protection is applied once, then removed.

-protections lists the active protections.
"""
import re

import discord

import shared_info

serversList = shared_info.serversList

LOTTERY_TOP = 14
_TOP = re.compile(r'\(?\s*(?:top[\s\-]*(\d{1,2})|1\s*-\s*(\d{1,2}))\s*(?:protected|prot\.?)?\s*\)?', re.I)
_LOTTERY = re.compile(r'\(?\s*lottery[\s\-]*(?:protected|prot\.?)\s*\)?', re.I)


def parse(text):
    """Returns (text without the protection, top N or None)."""
    m = _LOTTERY.search(text)
    if m:
        return (text[:m.start()] + text[m.end():]).strip(), LOTTERY_TOP
    m = _TOP.search(text)
    if m:
        n = int(m.group(1) or m.group(2))
        return (text[:m.start()] + text[m.end():]).replace('protected', '').strip(), n if n > 0 else None
    return text, None


def _store(sid):
    return serversList[str(sid)].setdefault('pickprotections', {})


def get(sid, dpid):
    return _store(sid).get(str(dpid))


def label(sid, dpid):
    pr = get(sid, dpid)
    return f" (top {pr['top']} protected)" if pr else ''


def save_from_trade(sid, export, asset, newOwner):
    """Called for each traded pick. A protection written in the trade replaces any old one;
    a pick going back to its original team loses its protection."""
    dpid = str(asset['id'])
    dp = next((d for d in export.get('draftPicks', []) if str(d['dpid']) == dpid), None)
    if dp is None:
        return
    if newOwner == dp['originalTid']:
        _store(sid).pop(dpid, None)
        return
    if asset.get('protection'):
        _store(sid)[dpid] = {'top': int(asset['protection']), 'season': dp['season'], 'round': dp['round'],
                             'originalTid': dp['originalTid']}


def apply(sid, export):
    """Resolve protections whose pick now has a number. Returns announcement lines (empty if nothing)."""
    store = _store(sid)
    if not store:
        return []
    teams = {t['tid']: t for t in export['teams']}
    picks = {str(d['dpid']): d for d in export.get('draftPicks', [])}
    lines = []
    for dpid in list(store.keys()):
        pr = store[dpid]
        dp = picks.get(dpid)
        if dp is None:
            # the pick was used or no longer exists
            store.pop(dpid)
            continue
        num = dp.get('pick') or 0
        if num <= 0:
            continue
        orig = teams.get(dp['originalTid'], {}).get('abbrev', '?')
        owner = teams.get(dp['tid'], {}).get('abbrev', '?')
        rnd = {1: '1st', 2: '2nd', 3: '3rd'}.get(dp['round'], f"round {dp['round']}")
        if dp['tid'] == dp['originalTid']:
            store.pop(dpid)
            continue
        if num <= pr['top']:
            dp['tid'] = dp['originalTid']
            lines.append(f"🛡️ **{dp['season']} {rnd} ({orig})** landed at **#{num}**, inside its top-{pr['top']} protection. "
                         f"It stays with **{orig}**; {owner} gets nothing.")
        else:
            lines.append(f"✅ **{dp['season']} {rnd} ({orig})** landed at **#{num}**, outside its top-{pr['top']} protection. "
                         f"It conveys to **{owner}**.")
        store.pop(dpid)
    return lines


async def apply_and_announce(message, export):
    """Run after a new export is loaded or before the draft. Saves and posts if anything changed."""
    sid = str(message.guild.id)
    lines = apply(sid, export)
    if not lines:
        return False
    import basics
    from data_dir import data_path
    await basics.save_db(export, data_path(f"exports/{sid}-export.json"))
    await basics.save_db(serversList)
    embed = discord.Embed(title='Pick protections', description='\n'.join(lines)[:4000])
    sent = False
    try:
        ch_id = int(str(serversList[sid].get('tradeannouncechannel', '')).replace('<#', '').replace('>', ''))
        ch = shared_info.bot.get_channel(ch_id)
        if ch is not None:
            await ch.send(embed=embed)
            sent = ch.id == message.channel.id
    except Exception:
        pass
    if not sent:
        await message.channel.send(embed=embed)
    if any(l.startswith('🛡️') for l in lines):
        await message.channel.send('Protected picks went back to their original teams. Run -updateexport and import the new export into BBGM.')
    return True


async def process_text(text, message):
    """-protections: list active protections."""
    sid = str(message.guild.id)
    export = shared_info.serverExports[sid]
    teams = {t['tid']: t['abbrev'] for t in export['teams']}
    picks = {str(d['dpid']): d for d in export.get('draftPicks', [])}
    lines = []
    for dpid, pr in sorted(_store(sid).items(), key=lambda kv: (kv[1]['season'], kv[1]['round'])):
        dp = picks.get(dpid)
        if dp is None:
            continue
        rnd = {1: '1st', 2: '2nd', 3: '3rd'}.get(dp['round'], f"round {dp['round']}")
        lines.append(f"**{dp['season']} {rnd} ({teams.get(dp['originalTid'], '?')})** — owned by "
                     f"{teams.get(dp['tid'], '?')}, top {pr['top']} protected")
    await message.channel.send(embed=discord.Embed(
        title='Pick protections', description='\n'.join(lines) or 'No protected picks.'))
