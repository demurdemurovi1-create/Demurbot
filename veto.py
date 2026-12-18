"""-veto: mods undo a finished trade.

  -veto            list the recent trades the bot made, numbered
  -veto N          undo trade #N from that list (players and picks go back, pick protections restored)
  -veto N force    undo even if some assets have moved since (those are skipped)

Trades are logged by input_trade.py (serversList[sid]['tradelog']). Only trades made through the bot
after this update can be vetoed.
"""
import datetime

import discord

import shared_info

serversList = shared_info.serversList


def _log(sid):
    return serversList[str(sid)].setdefault('tradelog', [])


def _summary(entry, teams):
    a, b = (teams.get(t, {}).get('abbrev', '?') for t in entry['tids'])
    given = {}
    for m in entry['moves']:
        given.setdefault(m['from'], []).append(m.get('descrip') or f"{m['type']} {m['id']}")
    sa = ', '.join(given.get(entry['tids'][0], [])) or 'nothing'
    sb = ', '.join(given.get(entry['tids'][1], [])) or 'nothing'
    return f"**{a}** send {sa} ↔ **{b}** send {sb}"


async def process_text(text, message):
    sid = str(message.guild.id)
    export = shared_info.serverExports[sid]
    teams = {t['tid']: t for t in export['teams']}
    log = [e for e in _log(sid) if not e.get('vetoed')]
    recent = list(reversed(log))[:10]

    if len(text) < 2 or not text[1].isdigit():
        if not recent:
            await message.channel.send('No trades to veto. (Only trades made through the bot after the veto update are logged.)')
            return
        lines = []
        for i, e in enumerate(recent, 1):
            when = datetime.datetime.fromtimestamp(e['time'], datetime.timezone.utc).strftime('%b %d %H:%M UTC')
            lines.append(f"`#{i}` {when} — {_summary(e, teams)}")
        await message.channel.send(embed=discord.Embed(
            title='Recent trades', description='\n'.join(lines)[:4000] + '\n\nUndo one with `-veto [number]`.'))
        return

    n = int(text[1])
    if not 1 <= n <= len(recent):
        await message.channel.send(f"No trade #{n}. Run `-veto` to see the list.")
        return
    entry = recent[n - 1]
    force = len(text) > 2 and text[2].lower() == 'force'
    players = {p['pid']: p for p in export['players']}
    picks = {d['dpid']: d for d in export.get('draftPicks', [])}

    # check every asset is still where the trade put it
    problems = []
    for m in entry['moves']:
        where = players.get(m['id']) if m['type'] == 'player' else picks.get(m['id'])
        if where is None:
            problems.append(f"{m.get('descrip') or m['id']} no longer exists (retired or pick used)")
        elif where['tid'] != m['to']:
            owner = teams.get(where['tid'], {}).get('abbrev', 'FA' if where['tid'] == -1 else str(where['tid']))
            problems.append(f"{m.get('descrip') or m['id']} has moved since (now {owner})")
    if problems and not force:
        await message.channel.send(embed=discord.Embed(
            title="Can't veto cleanly", description='\n'.join(problems) +
            f"\n\nUse `-veto {n} force` to undo the rest anyway (these assets will be skipped)."))
        return

    import protections
    undone, skipped = [], []
    season = export['gameAttributes']['season']
    for m in entry['moves']:
        where = players.get(m['id']) if m['type'] == 'player' else picks.get(m['id'])
        if where is None or where['tid'] != m['to']:
            skipped.append(m.get('descrip') or str(m['id']))
            continue
        where['tid'] = m['from']
        if m['type'] == 'player':
            tr = where.get('transactions') or []
            if tr and tr[-1].get('type') == 'trade' and tr[-1].get('tid') == m['to'] and tr[-1].get('fromTid') == m['from']:
                tr.pop()
            for t in export['teams']:
                if t['tid'] == m['from'] and t.get('seasons') and m.get('tradedAwayValue'):
                    t['seasons'][-1]['numPlayersTradedAway'] = max(0, t['seasons'][-1]['numPlayersTradedAway'] - m['tradedAwayValue'])
        else:
            store = serversList[sid].setdefault('pickprotections', {})
            if m.get('protection'):
                store[str(m['id'])] = m['protection']
            else:
                store.pop(str(m['id']), None)
        undone.append(m.get('descrip') or str(m['id']))

    # remove the trade event so the trade-back rule doesn't count it
    export['events'] = [e for e in export.get('events', []) if not (e.get('type') == 'trade' and e.get('eid') == entry['eid'])]
    entry['vetoed'] = True

    import basics
    from data_dir import data_path
    await basics.save_db(export, data_path(f"exports/{sid}-export.json"))
    await basics.save_db(serversList)

    a, b = (teams.get(t, {}) for t in entry['tids'])
    announce = (f">>> **Trade vetoed** ❌\n---\nThe trade between the {a.get('region', '')} {a.get('name', '')} and the "
                f"{b.get('region', '')} {b.get('name', '')} has been vetoed by the league. Everything goes back to its "
                f"original team: {', '.join(undone)}." + (f"\n(Not reversed: {', '.join(skipped)})" if skipped else '') + "\n---")
    try:
        ch = shared_info.bot.get_channel(int(str(serversList[sid].get('tradeannouncechannel', '')).replace('<#', '').replace('>', '')))
        if ch is not None and ch.id != message.channel.id:
            await ch.send(announce)
    except Exception:
        pass
    await message.channel.send(announce + '\nRun -updateexport and import the new export into BBGM.')
