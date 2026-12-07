"""-refusals [season] [team]: players who declined their team's re-sign offer in -runresign.

-runresign saves every declined offer in serversList[serverId]['refusals'][season].
"""
import discord

import shared_info

serversList = shared_info.serversList


async def process_text(text, message):
    sid = str(message.guild.id)
    export = shared_info.serverExports.get(sid)
    season = export['gameAttributes']['season'] if export else None
    team = None
    for w in text[1:]:
        if w.isdigit() and len(w) == 4:
            season = int(w)
        else:
            team = w.upper()
    data = serversList[sid].get('refusals', {})
    rows = data.get(str(season), [])
    if team:
        rows = [r for r in rows if r.get('abbrev', '').upper() == team]
    title = f"{season} re-sign refusals" + (f" — {team}" if team else '')
    if not rows:
        seasons = ', '.join(sorted(data.keys())) or 'none yet'
        await message.channel.send(embed=discord.Embed(
            title=title, description='Nobody has declined a re-sign offer' + (f' from {team}' if team else '') +
            f" this season.\nSeasons with saved refusals: {seasons}.\n"
            "(Only refusals from -runresign after this update are saved.)"))
        return
    rows = sorted(rows, key=lambda r: (r.get('abbrev', ''), -r.get('ovr', 0)))
    lines = [f"**{r['name']}** ({r['abbrev']}, {r.get('ovr', '?')} OVR, {r.get('age', '?')}) — declined "
             f"${r['amount']}M/{r['years']} yr{'s' if r['years'] != 1 else ''} ({r['chance']}% chance)" for r in rows]
    for i in range(0, len(lines), 20):
        await message.channel.send(embed=discord.Embed(
            title=title + (' (cont.)' if i else ''),
            description=(f"{len(rows)} player(s) refused to re-sign. They become free agents.\n\n" if i == 0 else '')
            + '\n'.join(lines[i:i + 20])))
