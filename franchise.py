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
import franchise_econ as econ
import franchise_events as events

serversList = shared_info.serversList

REVENUE_SHARE = 0.10      # above-average earners send 10% of the excess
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
    teams = []
    for t in export['teams']:
        if t.get('disabled', False):
            continue
        acct = account(ci['serverId'], t['tid'])
        if has_cash(acct):
            teams.append((t, acct, committed_payroll(export, t['tid'], season)))
    if not teams:
        embed.add_field(name='Nobody to pay', value='No team has cash set up yet. Use `-setcash` first.')
        return embed

    line = econ.tax_line(export)
    rate = econ.tax_rate(export)
    floor = econ.salary_floor(export)
    notes = {t['tid']: [] for t, _, _ in teams}

    # salaries + salary floor + luxury tax
    tax_pool = 0
    for t, acct, owed in teams:
        record(acct, season, -owed, f"{season} salaries")
        if owed < floor:
            short = floor - owed
            record(acct, season, -short, f"{season} salary floor (payroll under {money(floor)})")
            notes[t['tid']].append(f"floor {money(short)}")
        if owed > line:
            tax = rate * (owed - line)
            tax_pool += tax
            record(acct, season, -tax, f"{season} luxury tax ({money(owed - line)} over x{rate})")
            notes[t['tid']].append(f"tax {money(tax)}")
    under = [(t, acct) for t, acct, owed in teams if owed <= line]
    if tax_pool and under:
        share = tax_pool / len(under)
        for t, acct in under:
            record(acct, season, share, f"{season} luxury tax share")
            notes[t['tid']].append(f"tax share +{money(share)}")

    # revenue sharing: last season's above-average earners send 10% of the excess to below-average teams
    prev = str(season - 1)
    revs = [(t, acct, acct.get('revenue', {}).get(prev)) for t, acct, _ in teams]
    revs = [r for r in revs if isinstance(r[2], (int, float))]
    if len(revs) >= 2:
        avg = sum(r[2] for r in revs) / len(revs)
        pool = 0
        for t, acct, r in revs:
            if r > avg:
                give = (r - avg) * REVENUE_SHARE
                pool += give
                record(acct, season, -give, f"{season} revenue sharing (paid)")
                notes[t['tid']].append(f"rev share {money(-give)}")
        poor = [(t, acct) for t, acct, r in revs if r < avg]
        if pool and poor:
            for t, acct in poor:
                record(acct, season, pool / len(poor), f"{season} revenue sharing (received)")
                notes[t['tid']].append(f"rev share +{money(pool / len(poor))}")

    # arena upkeep: paid if the team can afford it, otherwise the arena wears down
    for t, acct, owed in teams:
        for label, up, ckey, cond in (('arena', econ.upkeep(export, acct), 'condition', econ.condition),
                                      ('practice facility', econ.facility_upkeep(export, acct), 'fcondition', econ.facility_condition)):
            if up <= 0:
                continue
            if acct['cash'] >= up:
                record(acct, season, -up, f"{season} {label} upkeep")
                notes[t['tid']].append(f"{label} upkeep {money(up)}")
            else:
                acct[ckey] = max(0.0, cond(acct) - econ.CONDITION_LOSS)
                notes[t['tid']].append(f"⚠️ couldn't pay {label} upkeep, now at {int(cond(acct) * 100)}%")

    # random events (unanswered events from last season resolve with option 2 first)
    expire_events(ci['serverId'], export)
    event_lines = []
    for t, acct, owed in teams:
        if acct.get('event'):
            event_lines.append(f"**{t['abbrev']}** still has an event waiting (`-event {t['abbrev']}`)")
            continue
        ev = events.roll(export, t, acct, chance=event_chance(ci['serverId']))
        if ev is not None:
            event_lines.append(await start_event(t, acct, ev, season))

    lines = []
    broke = []
    for t, acct, owed in teams:
        extra = f" ({', '.join(notes[t['tid']])})" if notes[t['tid']] else ''
        lines.append(f"**{t['abbrev']}** salaries {money(owed)}{extra} → {money(acct['cash'])}")
        if acct['cash'] < 0:
            broke.append(t['abbrev'])
    if season not in fr['paid']:
        fr['paid'].append(season)
    await basics.save_db(serversList)
    embed.title = f"{season} salaries paid"
    embed.description = (f"Tax line {money(line)} (x{rate}) · salary floor {money(floor)}"
                         + (f" · {money(tax_pool)} in luxury tax shared by {len(under)} teams" if tax_pool else ''))
    for i in range(0, len(lines), 12):
        embed.add_field(name='​', value='\n'.join(lines[i:i + 12]), inline=False)
    if broke:
        embed.add_field(name='In debt', value=', '.join(broke) +
                        ' — these teams can\'t add salary (re-signings, free agents, options) until they\'re back in the black.',
                        inline=False)
    for i in range(0, len(event_lines), 6):
        embed.add_field(name='Season events' if i == 0 else '\u200b', value='\n'.join(event_lines[i:i + 6])[:1024], inline=False)
    return embed


# ------------------------------------------------------------------ events
async def _dm_owner(acct, text):
    try:
        if acct.get('owner') and shared_info.bot:
            user = shared_info.bot.get_user(int(acct['owner'])) or await shared_info.bot.fetch_user(int(acct['owner']))
            await user.send(text)
    except Exception as e:
        print(f"franchise DM failed: {e}")


def event_chance(serverId):
    """Chance (0-1) that each team gets an event at payday. Set with -eventchance."""
    return _franchise(serverId).get('eventchance', events.EVENT_CHANCE * 100) / 100


async def eventchance(embed, text, ci, export):
    fr = _franchise(ci['serverId'])
    if len(text) > 1:
        try:
            v = float(text[1].rstrip('%'))
            if not 0 <= v <= 100:
                raise ValueError
            fr['eventchance'] = v
            await basics.save_db(serversList)
        except ValueError:
            embed.add_field(name='Format', value='`-eventchance [0-100]`, e.g. `-eventchance 100` so every team gets an event every season.')
            return embed
    pct = event_chance(ci['serverId']) * 100
    pct_txt = f"{pct:g}%"
    embed.add_field(name='Event chance', value=f"Each team has a **{pct_txt}** chance of an event when `-paysalaries` runs." +
                    (" Every team is guaranteed one." if pct >= 100 else '') +
                    "\nChange it with `-eventchance [0-100]`. `-rollevent` always gives an event.", inline=False)
    return embed


async def start_event(t, acct, ev, season):
    """Apply an automatic event, or store a choice event and DM the owner. Returns a summary line."""
    if 'choice' in ev:
        acct['event'] = ev
        who = f"<@{acct['owner']}>" if acct.get('owner') else 'a mod'
        await _dm_owner(acct, f"**{ev['title']}** ({t['region']} {t['name']})\n{ev['text']}\n"
                              + '\n'.join(f"`-event {i + 1}` → {o['label']}" for i, o in enumerate(ev['choice']))
                              + "\nIf you don't answer within 48 hours, option 2 happens.")
        return f"**{t['abbrev']}** {ev['title']} — waiting for {who} (`-event`)"
    note = events.apply_effect(acct, season, dict(ev, reason=ev['title']), record)
    return f"**{t['abbrev']}** {ev['title']}: {ev['text']}{note}"


async def rollevent(embed, text, ci, export):
    """Mod/testing: give one team (or all) an event right now, in any phase."""
    season = export['gameAttributes']['season']
    if len(text) < 2:
        embed.add_field(name='Format', value='`-rollevent [team]` or `-rollevent all` — triggers a random event right now.')
        return embed
    if text[1].lower() == 'all':
        targets = [t for t in export['teams'] if not t.get('disabled', False)]
    else:
        t = _team_by_abbrev(export, text[1])
        if t is None:
            embed.add_field(name='Unknown team', value=f"No team `{text[1]}`.")
            return embed
        targets = [t]
    lines = []
    for t in targets:
        acct = account(ci['serverId'], t['tid'])
        if not has_cash(acct):
            continue
        if acct.get('event'):
            lines.append(f"**{t['abbrev']}** already has an event waiting (`-event {t['abbrev']}`)")
            continue
        ev = events.roll(export, t, acct, force=True)
        if ev is not None:
            lines.append(await start_event(t, acct, ev, season))
    if not lines:
        embed.add_field(name='No events', value='Only teams with cash set can get events. Use `-setcash` first.')
        return embed
    await basics.save_db(serversList)
    embed.title = 'Events'
    for i in range(0, len(lines), 6):
        embed.add_field(name='\u200b', value='\n'.join(lines[i:i + 6])[:1024], inline=False)
    return embed


def resolve_event(acct, season, idx):
    ev = acct.pop('event')
    opt = ev['choice'][idx]
    effect = dict(opt, reason=f"{ev['title']}: {opt['label']}")
    note = events.apply_effect(acct, ev.get('season', season), effect, record)
    return f"{ev['title']}: {opt['label']}.{note}"


def expire_events(serverId, export):
    """Unanswered events older than 48h (or from a past season) resolve with option 2."""
    season = export['gameAttributes']['season']
    out = []
    for k, acct in _franchise(serverId)['teams'].items():
        ev = acct.get('event')
        if ev and events.expired(ev, season):
            out.append((k, resolve_event(acct, season, 1)))
    return out


async def event(embed, text, ci, export):
    team, args = _can_manage(ci, export, text)
    if team is None:
        embed.add_field(name='Not allowed', value=args)
        return embed
    acct = account(ci['serverId'], team['tid'], create=True)
    ev = acct.get('event')
    if not ev:
        embed.add_field(name='No event waiting', value=f"{team['abbrev']} has no decision to make right now.")
        return embed
    if args and args[0] in ('1', '2'):
        result = resolve_event(acct, export['gameAttributes']['season'], int(args[0]) - 1)
        await basics.save_db(serversList)
        embed.add_field(name='Decision made', value=f"{team['abbrev']} — {result}", inline=False)
        if has_cash(acct):
            embed.add_field(name='Cash', value=money(acct['cash']))
        return embed
    left = max(0, int((ev['created'] + events.ANSWER_SECONDS - __import__('time').time()) / 3600))
    embed.add_field(name=ev['title'], value=ev['text'] + '\n\n' +
                    '\n'.join(f"`-event {i + 1}` → {o['label']}" for i, o in enumerate(ev['choice'])) +
                    f"\n\n{left}h left to answer. If nobody answers, option 2 happens.", inline=False)
    return embed


async def repair(embed, text, ci, export):
    team, args = _can_manage(ci, export, text)
    if team is None:
        embed.add_field(name='Not allowed', value=args)
        return embed
    acct = account(ci['serverId'], team['tid'], create=True)
    cond = econ.condition(acct)
    cost = econ.repair_cost(export, acct)
    if econ.arena_level(acct) == 0 or cond >= 1:
        embed.add_field(name='Nothing to repair', value=f"{team['abbrev']}'s arena is at {int(cond * 100)}% condition.")
        return embed
    if not args or args[0].lower() != 'buy':
        embed.add_field(name='Arena repair', value=f"{team['abbrev']}'s arena is at **{int(cond * 100)}%** condition, so upgrades give "
                                                   f"only {int(cond * 100)}% of their bonus.\nA full repair costs {money(cost)}. "
                                                   f"Pay with `-repair buy`.", inline=False)
        return embed
    if not has_cash(acct) or acct['cash'] < cost:
        embed.add_field(name='Not enough cash', value=f"Repair costs {money(cost)}; {team['abbrev']} has "
                                                      f"{money(acct['cash']) if has_cash(acct) else '$0'}.")
        return embed
    record(acct, export['gameAttributes']['season'], -cost, f"arena repair ({int(cond * 100)}% → 100%)")
    acct['condition'] = 1.0
    await basics.save_db(serversList)
    embed.add_field(name='Repaired 🔧', value=f"{team['abbrev']}'s arena is back to 100%. Cash left: {money(acct['cash'])}.")
    return embed


# ------------------------------------------------------------------ income
def collect_all(serverId, export):
    """Pay every team with cash for the games played since the last collection.
    Returns a list of summary lines (empty if there were no new games)."""
    fr = _franchise(serverId)
    season = export['gameAttributes']['season']
    lines = []
    for t in export['teams']:
        if t.get('disabled', False):
            continue
        acct = account(serverId, t['tid'])
        if not has_cash(acct):
            continue
        out, info = econ.collect_team(export, fr, t, acct)
        total = sum(out.values())
        if total <= 0:
            continue
        parts = [f"{econ.LABELS[k]} {money(v)}" for k, v in out.items() if v > 0]
        games_txt = []
        if info['home']:
            games_txt.append(f"{info['home']} home games, ~{info['attendance']:,} fans")
        if info['phome']:
            games_txt.append(f"{info['phome']} playoff home games")
        reason = f"income ({'; '.join(games_txt) or str(info['gp']) + ' games'}): " + ', '.join(parts)
        record(acct, season, total, reason)
        rev = acct.setdefault('revenue', {})
        rev[str(season)] = round(rev.get(str(season), 0) + total, 2)
        lines.append(f"**{t['abbrev']}** +{money(total)} → {money(acct['cash'])}")
    return lines


async def auto_collect(message):
    """Called after a new export is loaded: pays out income for new games."""
    sid = str(message.guild.id)
    if not enabled(sid) or sid not in shared_info.serverExports:
        return
    lines = collect_all(sid, shared_info.serverExports[sid])
    if not lines:
        return
    await basics.save_db(serversList)
    embed = discord.Embed(title='Team income collected', description='Income from games played since the last update.')
    for i in range(0, len(lines), 15):
        embed.add_field(name='​', value='\n'.join(lines[i:i + 15]), inline=False)
    await message.channel.send(embed=embed)


async def collect(embed, text, ci, export):
    lines = collect_all(ci['serverId'], export)
    embed.title = 'Team income collected'
    if not lines:
        embed.add_field(name='Nothing new', value='No games have been played since the last collection '
                                                  '(or no team has cash set up). This also runs by itself when a new export is loaded.')
        return embed
    await basics.save_db(serversList)
    for i in range(0, len(lines), 15):
        embed.add_field(name='​', value='\n'.join(lines[i:i + 15]), inline=False)
    return embed


def _can_manage(ci, export, text):
    """Owners manage their own team. Anyone may name a team first (`-renovate CHI buy`),
    but only that team's owner or a mod is allowed. Returns (team, remaining args) or (None, error)."""
    args = text[1:]
    if args and _team_by_abbrev(export, args[0]) is not None:
        named = _team_by_abbrev(export, args[0])
        acct = account(ci['serverId'], named['tid'])
        if ci['isMod'] or (acct and acct.get('owner') == ci['userId']):
            return named, args[1:]
        return None, 'Only that team\'s owner or a mod can do that.'
    for k, a in _franchise(ci['serverId'])['teams'].items():
        if a.get('owner') == ci['userId']:
            return _team_by_tid(export, int(k)), args
    return None, 'Only team owners can do this. Mods can name a team first, e.g. `CHI`.'


async def arena(embed, text, ci, export):
    team = _team_by_abbrev(export, text[1]) if len(text) > 1 else _users_team(ci['serverId'], export, ci['userId'])
    if team is None:
        embed.add_field(name='Which team?', value='Use `-arena [team abbreviation]`.')
        return embed
    acct = account(ci['serverId'], team['tid'], create=True)
    fr = _franchise(ci['serverId'])
    season = export['gameAttributes']['season']
    lvl = econ.arena_level(acct)
    g = econ.per_game(export, fr, team, acct)
    embed.title = f"{team['region']} {team['name']} arena"
    built = ', '.join(t['name'] for t in econ.ARENA_TIERS[:lvl]) or 'No upgrades yet'
    embed.add_field(name='Upgrades', value=built, inline=False)
    embed.add_field(name='Capacity', value=f"{econ.arena_capacity(acct):,}", inline=True)
    embed.add_field(name='Ticket price', value=f"${econ.ticket_price(export, acct)} (normal ${econ.team_normal_price(export, acct)})", inline=True)
    embed.add_field(name='Expected crowd', value=f"{g['attendance']:,}", inline=True)
    embed.add_field(name='Per home game', value=f"tickets {money(g['tickets'])} · local TV {money(g['localtv'])} · merch {money(g['merch'])}\n"
                                                f"plus national TV {money(econ.national_tv_per_game(export, fr))} every game", inline=False)
    if lvl:
        embed.add_field(name='Condition', value=f"{int(econ.condition(acct) * 100)}%" +
                        (' — `-repair` to fix' if econ.condition(acct) < 1 else ''), inline=True)
        embed.add_field(name='Upkeep per season', value=money(econ.upkeep(export, acct)), inline=True)
    mod = econ.season_interest_mod(acct, season)
    if mod:
        embed.add_field(name='Events this season', value=f"{'+' if mod > 0 else ''}{int(round(mod * 100))}% fan interest", inline=True)
    rev = acct.get('revenue', {}).get(str(season))
    if rev:
        embed.add_field(name=f'{season} income so far', value=money(rev), inline=True)
    if lvl < len(econ.ARENA_TIERS):
        nxt = econ.ARENA_TIERS[lvl]
        cost = nxt['cost'] * 1000 * econ.cap_scale(export)
        embed.add_field(name='Next upgrade', value=f"{nxt['name']} for {money(cost)} — owner: `-renovate buy`", inline=False)
    return embed


async def ticketprice(embed, text, ci, export):
    team, args = _can_manage(ci, export, text)
    if team is None:
        embed.add_field(name='Not allowed', value=args)
        return embed
    acct = account(ci['serverId'], team['tid'], create=True)
    normal = econ.default_price(export)
    if not args:
        embed.add_field(name='Ticket price', value=f"{team['abbrev']} charges ${econ.ticket_price(export, acct)} (normal ${normal}).\n"
                                                   f"Change it with `-ticketprice [dollars]`, or `-ticketprice normal`.")
        return embed
    if args[0].lower() == 'normal':
        acct.pop('ticketprice', None)
    else:
        try:
            price = int(round(float(args[0].replace('$', ''))))
        except ValueError:
            embed.add_field(name='Format', value='`-ticketprice [dollars]`, e.g. `-ticketprice 95`')
            return embed
        lo, hi = max(5, normal // 4), normal * 3
        if not lo <= price <= hi:
            embed.add_field(name='Out of range', value=f"Pick a price between ${lo} and ${hi}.")
            return embed
        acct['ticketprice'] = price
    await basics.save_db(serversList)
    g = econ.per_game(export, _franchise(ci['serverId']), team, acct)
    embed.add_field(name='Ticket price set', value=f"{team['abbrev']} now charges ${econ.ticket_price(export, acct)}. "
                                                   f"Expected crowd {g['attendance']:,}, about {money(g['tickets'])} per home game.")
    return embed


async def renovate(embed, text, ci, export):
    team, args = _can_manage(ci, export, text)
    if team is None:
        embed.add_field(name='Not allowed', value=args)
        return embed
    acct = account(ci['serverId'], team['tid'], create=True)
    lvl = econ.arena_level(acct)
    lines = []
    for i, t in enumerate(econ.ARENA_TIERS):
        cost = t['cost'] * 1000 * econ.cap_scale(export)
        mark = '✅' if i < lvl else ('➡️' if i == lvl else '⬜')
        fx = [f"+{int(t['interest'] * 100)}% fans", f"+{int(t['premium'] * 100)}% ticket price"]
        if t['merch']:
            fx.append(f"+{int(t['merch'] * 100)}% merch")
        if t['localtv']:
            fx.append(f"+{int(t['localtv'] * 100)}% local TV")
        if t['capacity']:
            fx.append(f"+{t['capacity']:,} seats")
        lines.append(f"{mark} **{t['name']}** — {money(cost)}, upkeep {money(cost * econ.UPKEEP_RATE)}/season\n　{', '.join(fx)}")
    if lvl >= len(econ.ARENA_TIERS):
        embed.add_field(name='Arena', value='\n'.join(lines) + '\n\nEvery upgrade is done!', inline=False)
        return embed
    nxt = econ.ARENA_TIERS[lvl]
    cost = nxt['cost'] * 1000 * econ.cap_scale(export)
    if not args or args[0].lower() != 'buy':
        embed.add_field(name=f"{team['abbrev']} arena upgrades", value='\n'.join(lines) +
                        f"\n\nBuy the next one with `-renovate buy`. Upkeep is charged with salaries each season; "
                        f"if a team can't pay it, the arena loses {int(econ.CONDITION_LOSS * 100)}% condition.", inline=False)
        return embed
    if not has_cash(acct) or acct['cash'] < cost:
        have = money(acct['cash']) if has_cash(acct) else '$0'
        embed.add_field(name='Not enough cash', value=f"{nxt['name']} costs {money(cost)}; {team['abbrev']} has {have}.")
        return embed
    acct['arena'] = lvl + 1
    record(acct, export['gameAttributes']['season'], -cost, f"arena upgrade: {nxt['name']}")
    await basics.save_db(serversList)
    embed.add_field(name='Upgrade built! 🏗️', value=f"{team['region']} {team['name']} built **{nxt['name']}** for {money(cost)}. "
                                                    f"Cash left: {money(acct['cash'])}.")
    return embed


async def facility(embed, text, ci, export):
    """-facility [team] shows it; owners: -facility buy / -facility repair."""
    args = text[1:]
    action = args[-1].lower() if args and args[-1].lower() in ('buy', 'repair') else None
    if action:
        team, rest = _can_manage(ci, export, text[:-1])
        if team is None:
            embed.add_field(name='Not allowed', value=rest)
            return embed
    else:
        team = _team_by_abbrev(export, args[0]) if args else _users_team(ci['serverId'], export, ci['userId'])
        if team is None:
            embed.add_field(name='Which team?', value='Use `-facility [team abbreviation]`.')
            return embed
    acct = account(ci['serverId'], team['tid'], create=True)
    season = export['gameAttributes']['season']
    lvl = econ.facility_level(acct)
    cond = econ.facility_condition(acct)
    scale_ = econ.cap_scale(export)
    if action == 'buy':
        if lvl >= len(econ.FACILITY_TIERS):
            embed.add_field(name='Maxed out', value=f"{team['abbrev']} already has every facility upgrade.")
            return embed
        nxt = econ.FACILITY_TIERS[lvl]
        cost = nxt['cost'] * 1000 * scale_
        if not has_cash(acct) or acct['cash'] < cost:
            embed.add_field(name='Not enough cash', value=f"{nxt['name']} costs {money(cost)}; {team['abbrev']} has "
                                                          f"{money(acct['cash']) if has_cash(acct) else '$0'}.")
            return embed
        acct['facility'] = lvl + 1
        record(acct, season, -cost, f"practice facility: {nxt['name']}")
        await basics.save_db(serversList)
        embed.add_field(name='Facility built! 🏋️', value=f"{team['region']} {team['name']} built **{nxt['name']}** for {money(cost)}. "
                                                         f"Cash left: {money(acct['cash'])}.")
        return embed
    if action == 'repair':
        cost = econ.facility_repair_cost(export, acct)
        if lvl == 0 or cond >= 1:
            embed.add_field(name='Nothing to repair', value=f"{team['abbrev']}'s facility is at {int(cond * 100)}%.")
            return embed
        if not has_cash(acct) or acct['cash'] < cost:
            embed.add_field(name='Not enough cash', value=f"Repair costs {money(cost)}.")
            return embed
        record(acct, season, -cost, f"practice facility repair ({int(cond * 100)}% → 100%)")
        acct['fcondition'] = 1.0
        await basics.save_db(serversList)
        embed.add_field(name='Repaired 🔧', value=f"{team['abbrev']}'s facility is back to 100%. Cash left: {money(acct['cash'])}.")
        return embed
    embed.title = f"{team['region']} {team['name']} practice facility"
    lines = []
    for i, t in enumerate(econ.FACILITY_TIERS):
        mark = '✅' if i < lvl else ('➡️' if i == lvl else '⬜')
        cost = t['cost'] * 1000 * scale_
        lines.append(f"{mark} **{t['name']}** — {money(cost)}, upkeep {money(cost * econ.UPKEEP_RATE)}/season\n"
                     f"　good season +{t['good']} rating point{'s' if t['good'] > 1 else ''}, great season +{t['great']}")
    embed.add_field(name='Upgrades', value='\n'.join(lines), inline=False)
    if lvl:
        embed.add_field(name='Condition', value=f"{int(cond * 100)}%" + (' — `-facility repair`' if cond < 1 else ''), inline=True)
        embed.add_field(name='Upkeep per season', value=money(econ.facility_upkeep(export, acct)), inline=True)
    embed.add_field(name='How it works', value=(
        f"Once a season, players on the team who played well get a small boost to some of their best ratings.\n"
        f"Good season: {econ.MIN_GP}+ games, {econ.MIN_MPG}+ min/game, PER {econ.GOOD_PER}+. Great season: PER {econ.GREAT_PER}+. "
        f"Players over {econ.MAX_AGE} don't get boosts. A worn-down facility gives smaller boosts.\n"
        f"Owners: `-facility buy` for the next upgrade."), inline=False)
    return embed


async def facilityprogs(embed, text, ci, export):
    """Mod: apply this season's practice-facility boosts (once per season)."""
    import random
    import player_commands
    from data_dir import data_path
    ga = export['gameAttributes']
    season = ga['season']
    fr = _franchise(ci['serverId'])
    force = len(text) > 1 and text[1].lower() == 'force'
    if ga['phase'] < 3:
        embed.add_field(name='Not yet', value='Run this after the regular season ends (playoffs, draft, re-signings or free agency), '
                                              'so the whole season counts.')
        return embed
    done = fr.setdefault('facprogs', [])
    if season in done and not force:
        embed.add_field(name='Already done', value=f"Facility boosts for {season} were already given. `-facilityprogs force` to run again.")
        return embed
    lines = []
    for t in export['teams']:
        if t.get('disabled', False):
            continue
        acct = account(ci['serverId'], t['tid'])
        if not acct or not econ.facility_level(acct):
            continue
        for p in export['players']:
            if p['tid'] != t['tid'] or not p.get('ratings'):
                continue
            if season - p.get('born', {}).get('year', season) > econ.MAX_AGE:
                continue
            line = econ.season_line(p, season)
            pts, kind = econ.facility_points(acct, line)
            if pts <= 0:
                continue
            r = p['ratings'][-1]
            best = sorted((a for a in econ.DEV_ATTRS if a in r and r[a] < 100), key=lambda a: r[a], reverse=True)[:5]
            picks = random.sample(best, min(pts, len(best)))
            if not picks:
                continue
            old_ovr = r['ovr']
            gap = r['pot'] - r['ovr']
            for a in picks:
                r[a] += 1
            r['ovr'] = player_commands.ovr(r)
            r['pot'] = min(100, max(r['pot'], gap + r['ovr']))
            r['skills'] = player_commands.skills_from_comp(player_commands.calccompsingle(r, True))
            lines.append(f"**{p['firstName']} {p['lastName']}** ({t['abbrev']}, {kind} season, {line['per']:.1f} PER): "
                         + ', '.join(f"+1 {a}" for a in picks) + (f" → {old_ovr}→{r['ovr']} OVR" if r['ovr'] != old_ovr else ''))
    if season not in done:
        done.append(season)
    await basics.save_db(serversList)
    embed.title = f"{season} practice facility boosts"
    if not lines:
        embed.add_field(name='No boosts', value='No player on a team with a practice facility had a good enough season.')
        return embed
    await basics.save_db(export, data_path(f"exports/{ci['serverId']}-export.json"))
    for i in range(0, len(lines), 10):
        embed.add_field(name='\u200b', value='\n'.join(lines[i:i + 10])[:1024], inline=False)
    embed.add_field(name='Saved', value='Run -updateexport to get a new export link, then import it into BBGM.', inline=False)
    return embed


async def revenuescale(embed, text, ci, export):
    fr = _franchise(ci['serverId'])
    if len(text) > 1:
        try:
            v = float(text[1])
            if not 0.1 <= v <= 10:
                raise ValueError
            fr['revenuescale'] = v
            await basics.save_db(serversList)
        except ValueError:
            embed.add_field(name='Format', value='`-revenuescale [number]`, between 0.1 and 10. 1 is normal.')
            return embed
    embed.add_field(name='Revenue scale', value=f"x{fr.get('revenuescale', 1.0)} — all team income is multiplied by this. "
                                                f"Raise it if teams are going broke too fast, lower it if everyone is rich.")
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
    'collect': collect,
    'arena': arena,
    'ticketprice': ticketprice,
    'renovate': renovate,
    'revenuescale': revenuescale,
    'event': event,
    'rollevent': rollevent,
    'eventchance': eventchance,
    'facility': facility,
    'facilityprogs': facilityprogs,
    'repair': repair,
}

MOD_ONLY = ['facilityprogs', 'eventchance', 'rollevent', 'setowner', 'removeowner', 'setcash', 'addcash', 'paysalaries', 'franchise', 'collect', 'revenuescale']
SETUP_WHILE_OFF = ['franchise', 'setowner', 'removeowner', 'setcash', 'addcash']


async def process_text(text, message):
    export = shared_info.serverExports[str(message.guild.id)]
    season = export['gameAttributes']['season']
    command = str.lower(text[0])
    ci = {'serverId': str(message.guild.id), 'userId': str(message.author.id), 'message': message,
          'isMod': bool(getattr(getattr(message.author, 'guild_permissions', None), 'manage_messages', False))}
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
        if expire_events(ci['serverId'], export):
            await basics.save_db(serversList)
    except Exception as e:
        print(f"franchise expire_events error: {e}")
    try:
        embed = await commandFuncs[command](embed, text, ci, export)
    except Exception as e:
        print(f"franchise {command} error: {e}")
        import traceback
        traceback.print_exc()
        embed.add_field(name='Error', value='Something went wrong running that command.', inline=False)
    embed.set_footer(text=shared_info.embedFooter(message.guild))
    await message.channel.send(embed=embed)
