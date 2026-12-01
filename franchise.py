"""Franchise layer: team owners, team cash, salary payday and an affordability rule.

Money is stored in thousands, like BBGM contracts (150000 = $150M).
Data lives in servers.json under serversList[serverId]['franchise']:
    {'teams': {'<tid>': {'owner': '<discord user id>' or None,
                         'cash': <thousands> or missing,
                         'ledger': [{'season', 'amount', 'reason', 'balance'}, ...]}},
     'paid': [<seasons salaries were already charged for>]}

The whole feature is switched with `-franchise on/off` (or `-edit franchisemode on/off`),
stored as serversList[serverId]['franchisemode']. It is off by default.
While it's off nothing is limited, no salaries are charged, and only mods can use the
setup commands (setowner, setcash, addcash) to prepare before switching it on.
When on, only teams whose cash has been set are limited by money.
"""
import discord
import shared_info
import basics
import pull_info

serversList = shared_info.serversList

LEDGER_KEEP = 50          # entries kept per team
PHASE_RESIGN = 7          # BBGM phases: 7 = re-sign players, 8 = free agency


# ---------------------------------------------------------------- on / off
def enabled(serverId):
    return str(serversList.get(str(serverId), {}).get('franchisemode', 'off')).lower() == 'on'


# ---------------------------------------------------------------- data helpers
def _franchise(serverId):
    s = serversList[str(serverId)]
    if 'franchise' not in s or not isinstance(s['franchise'], dict):
        s['franchise'] = {'teams': {}, 'paid': []}
    s['franchise'].setdefault('teams', {})
    s['franchise'].setdefault('paid', [])
    return s['franchise']


def account(serverId, tid, create=False):
    teams = _franchise(serverId)['teams']
    key = str(tid)
    if key not in teams:
        if not create:
            return None
        teams[key] = {'owner': None, 'ledger': []}
    teams[key].setdefault('ledger', [])
    return teams[key]


def has_cash(acct):
    return acct is not None and isinstance(acct.get('cash'), (int, float))


def record(acct, season, amount, reason):
    """Add (or with a negative amount, take) money and write it to the ledger."""
    acct['cash'] = round(acct.get('cash', 0) + amount, 2)
    acct['ledger'].append({'season': season, 'amount': round(amount, 2),
                           'reason': reason, 'balance': acct['cash']})
    del acct['ledger'][:-LEDGER_KEEP]


def money(k):
    """Thousands -> '$12.5M' / '-$3M'."""
    m = round(k / 1000, 2)
    sign = '-' if m < 0 else ''
    m = abs(m)
    txt = f"{m:,.2f}".rstrip('0').rstrip('.')
    return f"{sign}${txt}M"


def parse_millions(word):
    """'150', '150m', '$150M', '-20' -> thousands. None if not a number."""
    w = str(word).lower().replace('$', '').replace(',', '').rstrip('m')
    try:
        return round(float(w) * 1000, 2)
    except ValueError:
        return None


# ------------------------------------------------------------ payroll / rules
def target_season(export):
    """Season a new contract would first be paid in.
    During re-signings / free agency that's next season, otherwise this season."""
    ga = export['gameAttributes']
    return ga['season'] + 1 if ga['phase'] >= PHASE_RESIGN else ga['season']


def committed_payroll(export, tid, season):
    """Salaries the team owes for `season`: its players plus released players (dead money)."""
    total = 0
    for p in export['players']:
        if p['tid'] == tid and p.get('contract', {}).get('exp', -1) >= season:
            total += p['contract']['amount']
    for r in export.get('releasedPlayers', []) or []:
        if r.get('tid') == tid and r.get('contract', {}).get('exp', -1) >= season:
            total += r['contract']['amount']
    return total


def afford_check(serverId, export, tid, amount):
    """Can team `tid` add a contract paying `amount` (thousands) per year?
    Returns (ok, explanation). Teams without cash set are never limited."""
    if not enabled(serverId):
        return True, ''
    acct = account(serverId, tid)
    if not has_cash(acct):
        return True, ''
    season = target_season(export)
    owed = committed_payroll(export, tid, season)
    cash = acct['cash']
    if cash >= owed + amount:
        return True, ''
    room = cash - owed
    return False, (f"Team cash is {money(cash)} and {season} payroll is already {money(owed)}, "
                   f"so they can only add {money(max(room, 0))} in salary (needed {money(amount)}).")


# ------------------------------------------------------------------- commands
def _team_by_abbrev(export, word):
    word = str(word).upper()
    for t in export['teams']:
        if t['abbrev'].upper() == word and not t.get('disabled', False):
            return t
    return None


def _team_by_tid(export, tid):
    for t in export['teams']:
        if t['tid'] == tid:
            return t
    return None


def _user_id(word):
    w = str(word)
    for x in ['<@!', '<@', '>']:
        w = w.replace(x, '')
    return w if w.isdigit() else None


def _gms(serverId, tid):
    tl = serversList[str(serverId)].get('teamlist', {})
    return [u for u, t in tl.items() if t == tid]


def _users_team(serverId, export, userId):
    """GM's team, else the team the user owns."""
    tid = serversList[str(serverId)].get('teamlist', {}).get(str(userId))
    if tid is not None:
        return _team_by_tid(export, tid)
    for k, a in _franchise(serverId)['teams'].items():
        if a.get('owner') == str(userId):
            return _team_by_tid(export, int(k))
    return None


async def bank(embed, text, ci, export):
    team = _team_by_abbrev(export, text[1]) if len(text) > 1 else _users_team(ci['serverId'], export, ci['userId'])
    if team is None:
        embed.add_field(name='Which team?', value='Use `-bank [team abbreviation]`, e.g. `-bank CHI`.')
        return embed
    acct = account(ci['serverId'], team['tid'])
    owner = f"<@{acct['owner']}>" if acct and acct.get('owner') else '*none*'
    gms = ', '.join(f"<@{u}>" for u in _gms(ci['serverId'], team['tid'])) or '*none*'
    embed.title = f"{team['region']} {team['name']} bank"
    embed.add_field(name='Owner', value=owner, inline=True)
    embed.add_field(name='GM', value=gms, inline=True)
    if not has_cash(acct):
        embed.add_field(name='Cash', value='Not set up yet. A mod can use `-setcash ' + team['abbrev'] + ' [millions]`.', inline=False)
        return embed
    season = target_season(export)
    owed = committed_payroll(export, team['tid'], season)
    embed.add_field(name='Cash', value=money(acct['cash']), inline=True)
    embed.add_field(name=f'{season} payroll', value=money(owed), inline=True)
    embed.add_field(name='Can add in salary', value=money(max(acct['cash'] - owed, 0)), inline=True)
    lines = [f"`{e['season']}` {'+' if e['amount'] >= 0 else ''}{money(e['amount'])} — {e['reason']}"
             for e in acct['ledger'][-10:]][::-1]
    embed.add_field(name='Recent transactions', value='\n'.join(lines) or '*none yet*', inline=False)
    return embed


async def moneyboard(embed, text, ci, export):
    embed.title = 'Team cash'
    season = target_season(export)
    rows = []
    for t in export['teams']:
        if t.get('disabled', False):
            continue
        acct = account(ci['serverId'], t['tid'])
        if has_cash(acct):
            owed = committed_payroll(export, t['tid'], season)
            rows.append((acct['cash'], f"**{t['abbrev']}** {money(acct['cash'])} (payroll {money(owed)})"))
    if not rows:
        embed.add_field(name='No team money yet', value='Mods: set cash with `-setcash [team] [millions]`.')
        return embed
    rows.sort(key=lambda r: r[0], reverse=True)
    lines = [r[1] for r in rows]
    for i in range(0, len(lines), 15):
        embed.add_field(name='​', value='\n'.join(lines[i:i + 15]), inline=False)
    return embed


async def owners(embed, text, ci, export):
    embed.title = 'Owners'
    lines = []
    for t in sorted(export['teams'], key=lambda t: t['abbrev']):
        if t.get('disabled', False):
            continue
        acct = account(ci['serverId'], t['tid'])
        o = f"<@{acct['owner']}>" if acct and acct.get('owner') else '*none*'
        lines.append(f"**{t['abbrev']}** - {o}")
    for i in range(0, len(lines), 18):
        embed.add_field(name='​', value='\n'.join(lines[i:i + 18]), inline=False)
    return embed


async def setowner(embed, text, ci, export):
    if len(text) != 3 or _team_by_abbrev(export, text[1]) is None or _user_id(text[2]) is None:
        embed.add_field(name='Format', value='`-setowner [team abbreviation] [@user]`')
        return embed
    team = _team_by_abbrev(export, text[1])
    uid = _user_id(text[2])
    if uid in serversList[ci['serverId']].get('teamlist', {}):
        embed.add_field(name='Note', value=f"<@{uid}> is also a GM. Owners are meant to be different people from GMs.", inline=False)
    account(ci['serverId'], team['tid'], create=True)['owner'] = uid
    await basics.save_db(serversList)
    embed.add_field(name='Owner set', value=f"<@{uid}> now owns the {team['region']} {team['name']}.")
    return embed


async def removeowner(embed, text, ci, export):
    team = _team_by_abbrev(export, text[1]) if len(text) == 2 else None
    if team is None:
        embed.add_field(name='Format', value='`-removeowner [team abbreviation]`')
        return embed
    acct = account(ci['serverId'], team['tid'])
    if acct:
        acct['owner'] = None
        await basics.save_db(serversList)
    embed.add_field(name='Owner removed', value=f"The {team['region']} {team['name']} have no owner now.")
    return embed


async def setcash(embed, text, ci, export):
    team = _team_by_abbrev(export, text[1]) if len(text) >= 3 else None
    amount = parse_millions(text[2]) if len(text) >= 3 else None
    if team is None or amount is None:
        embed.add_field(name='Format', value='`-setcash [team abbreviation] [millions]`, e.g. `-setcash CHI 150`.\n'
                                             'Use `-setcash all [millions]` to give every team the same amount.')
        return embed
    acct = account(ci['serverId'], team['tid'], create=True)
    season = export['gameAttributes']['season']
    record(acct, season, amount - acct.get('cash', 0), f"cash set to {money(amount)} by a mod")
    await basics.save_db(serversList)
    embed.add_field(name='Cash set', value=f"{team['abbrev']} now has {money(amount)}.")
    return embed


async def setcash_all(embed, text, ci, export):
    amount = parse_millions(text[2]) if len(text) >= 3 else None
    if amount is None:
        embed.add_field(name='Format', value='`-setcash all [millions]`')
        return embed
    season = export['gameAttributes']['season']
    n = 0
    for t in export['teams']:
        if t.get('disabled', False):
            continue
        acct = account(ci['serverId'], t['tid'], create=True)
        record(acct, season, amount - acct.get('cash', 0), f"cash set to {money(amount)} by a mod")
        n += 1
    await basics.save_db(serversList)
    embed.add_field(name='Cash set', value=f"All {n} teams now have {money(amount)}.")
    return embed


async def addcash(embed, text, ci, export):
    team = _team_by_abbrev(export, text[1]) if len(text) >= 3 else None
    amount = parse_millions(text[2]) if len(text) >= 3 else None
    if team is None or amount is None:
        embed.add_field(name='Format', value='`-addcash [team] [millions] [reason]`, e.g. `-addcash CHI 12 sponsor deal`.\n'
                                             'Use a negative number to take money away.')
        return embed
    acct = account(ci['serverId'], team['tid'], create=True)
    reason = ' '.join(text[3:]) or ('added by a mod' if amount >= 0 else 'removed by a mod')
    record(acct, export['gameAttributes']['season'], amount, reason)
    await basics.save_db(serversList)
    embed.add_field(name='Done', value=f"{team['abbrev']}: {'+' if amount >= 0 else ''}{money(amount)} ({reason}). "
                                       f"Cash is now {money(acct['cash'])}.")
    return embed


async def paysalaries(embed, text, ci, export):
    ga = export['gameAttributes']
    season = ga['season']
    fr = _franchise(ci['serverId'])
    force = len(text) > 1 and text[1].lower() == 'force'
    if ga['phase'] >= PHASE_RESIGN:
        embed.add_field(name='Not now', value=f"The {season} season is over (re-signings/free agency). "
                                              f"Run this once the {season + 1} season starts.")
        return embed
    if season in fr['paid'] and not force:
        embed.add_field(name='Already paid', value=f"Salaries for {season} were already charged. "
                                                   f"Use `-paysalaries force` to charge them again.")
        return embed
    lines = []
    broke = []
    for t in export['teams']:
        if t.get('disabled', False):
            continue
        acct = account(ci['serverId'], t['tid'])
        if not has_cash(acct):
            continue
        owed = committed_payroll(export, t['tid'], season)
        record(acct, season, -owed, f"{season} salaries")
        lines.append(f"**{t['abbrev']}** paid {money(owed)} → {money(acct['cash'])} left")
        if acct['cash'] < 0:
            broke.append(t['abbrev'])
    if not lines:
        embed.add_field(name='Nobody to pay', value='No team has cash set up yet. Use `-setcash` first.')
        return embed
    if season not in fr['paid']:
        fr['paid'].append(season)
    await basics.save_db(serversList)
    embed.title = f"{season} salaries paid"
    for i in range(0, len(lines), 15):
        embed.add_field(name='​', value='\n'.join(lines[i:i + 15]), inline=False)
    if broke:
        embed.add_field(name='In debt', value=', '.join(broke) +
                        ' — these teams can\'t add salary (re-signings, free agents, options) until they\'re back in the black.',
                        inline=False)
    return embed


async def franchise_toggle(embed, text, ci, export):
    s = serversList[ci['serverId']]
    if len(text) >= 2 and text[1].lower() in ('on', 'off'):
        s['franchisemode'] = text[1].lower()
        await basics.save_db(serversList)
    state = 'on' if enabled(ci['serverId']) else 'off'
    embed.title = 'Franchise mode'
    if state == 'on':
        embed.add_field(name='ON', value='Owners and team money are active. Teams with cash set can\'t re-sign or sign '
                                         'players they can\'t afford, and `-paysalaries` charges payroll.\n'
                                         'Turn off with `-franchise off`.', inline=False)
    else:
        embed.add_field(name='OFF', value='Nothing is limited by money and no salaries are charged. Mods can still prepare '
                                          'with `-setowner`, `-setcash` and `-addcash`; balances are kept.\n'
                                          'Turn on with `-franchise on`.', inline=False)
    return embed


async def setcash_router(embed, text, ci, export):
    if len(text) >= 2 and text[1].lower() == 'all':
        return await setcash_all(embed, text, ci, export)
    return await setcash(embed, text, ci, export)


commandFuncs = {
    'bank': bank,
    'moneyboard': moneyboard,
    'owners': owners,
    'setowner': setowner,
    'removeowner': removeowner,
    'setcash': setcash_router,
    'addcash': addcash,
    'paysalaries': paysalaries,
    'franchise': franchise_toggle,
}

MOD_ONLY = ['setowner', 'removeowner', 'setcash', 'addcash', 'paysalaries', 'franchise']
SETUP_WHILE_OFF = ['franchise', 'setowner', 'removeowner', 'setcash', 'addcash']


async def process_text(text, message):
    export = shared_info.serverExports[str(message.guild.id)]
    season = export['gameAttributes']['season']
    command = str.lower(text[0])
    ci = {'serverId': str(message.guild.id), 'userId': str(message.author.id), 'message': message}
    team = _users_team(ci['serverId'], export, ci['userId'])
    color = pull_info.tinfo(team)['color'] if team else pull_info.tgeneric(-1)['color']
    embed = discord.Embed(title='Franchise', description=f"{season} season", color=color)
    if not enabled(ci['serverId']) and command not in SETUP_WHILE_OFF:
        embed.add_field(name='Franchise mode is off',
                        value='Owners and team money are turned off on this server. A mod can turn them on with `-franchise on`.')
        embed.set_footer(text=shared_info.embedFooter(message.guild))
        await message.channel.send(embed=embed)
        return
    try:
        embed = await commandFuncs[command](embed, text, ci, export)
    except Exception as e:
        print(f"franchise {command} error: {e}")
        import traceback
        traceback.print_exc()
        embed.add_field(name='Error', value='Something went wrong running that command.', inline=False)
    embed.set_footer(text=shared_info.embedFooter(message.guild))
    await message.channel.send(embed=embed)
