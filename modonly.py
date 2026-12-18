"""-modonly: choose which commands only mods can use on this server.

  -modonly                 list commands that are mod-only here
  -modonly add cmd [cmd…]  make commands mod-only
  -modonly remove cmd …    let everyone use them again (also works for built-in mod commands)
Stored in serversList[sid]['modlocked'] / ['modunlocked']; main.py checks both.
"""
import discord

import shared_info

serversList = shared_info.serversList


async def process_text(text, message):
    import commands
    sid = str(message.guild.id)
    srv = serversList[sid]
    locked = srv.setdefault('modlocked', [])
    unlocked = srv.setdefault('modunlocked', [])
    prefix = srv.get('prefix', '-')
    action = text[1].lower() if len(text) > 1 else 'list'
    names = [w.lower().lstrip(prefix).lstrip('-') for w in text[2:]]

    if action in ('add', 'remove'):
        if not names:
            await message.channel.send(f"Format: `{prefix}modonly {action} command [command…]`")
            return
        done, unknown = [], []
        for c in names:
            if c not in commands.commands:
                unknown.append(c)
                continue
            if c == 'modonly':
                continue
            if action == 'add':
                if c in unlocked:
                    unlocked.remove(c)
                if c not in shared_info.modOnlyCommands and c not in locked:
                    locked.append(c)
            else:
                if c in locked:
                    locked.remove(c)
                if c in shared_info.modOnlyCommands and c not in unlocked:
                    unlocked.append(c)
            done.append(c)
        import basics
        await basics.save_db(serversList)
        msg = ''
        if done:
            msg += (f"🔒 Mod-only now: " if action == 'add' else "🔓 Everyone can use: ") + ', '.join(f"`{prefix}{c}`" for c in done)
        if unknown:
            msg += ('\n' if msg else '') + 'Not commands: ' + ', '.join(unknown)
        await message.channel.send(msg)
        return

    effective = sorted((set(shared_info.modOnlyCommands) - set(unlocked)) | set(locked))
    await message.channel.send(embed=discord.Embed(
        title='Mod-only commands', description=', '.join(f"`{prefix}{c}`" for c in effective)[:4000] +
        f"\n\nLock: `{prefix}modonly add command` · unlock: `{prefix}modonly remove command`"))
