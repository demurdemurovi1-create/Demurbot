"""Random franchise events, rolled for each team when a mod runs -paysalaries.

Some events just happen (money in or out, or a change in fan interest for the season).
Others give the owner a choice, answered with `-event 1` or `-event 2`. If nobody answers within
48 hours (or before next season's payday), option 2 happens.

Money is in thousands and scaled to the league's salary cap. Fan-interest changes last for the
current season only (they feed into attendance in franchise_econ.per_game).
"""
import random
import time

import franchise_econ as econ

EVENT_CHANCE = 0.5          # chance each team gets an event each season
ANSWER_SECONDS = 48 * 3600


def _star(export, tid):
    best = None
    for p in export['players']:
        if p['tid'] == tid and p.get('ratings'):
            ovr = p['ratings'][-1].get('ovr', 0)
            if best is None or ovr > best[0]:
                best = (ovr, f"{p.get('firstName', '')} {p.get('lastName', '')}".strip())
    return best


def _m(k):
    return round(k, 2)


def _add_mod(acct, season, interest, why):
    mods = [m for m in acct.get('mods', []) if m.get('season', 0) >= season - 1]
    mods.append({'season': season, 'interest': interest, 'why': why})
    acct['mods'] = mods


# Each event: weight, condition(export, team, acct) -> bool, build(...) -> dict
def _viral(export, team, acct, k, season):
    star = _star(export, team['tid'])
    amount = _m(k * random.uniform(3000, 8000))
    return {'title': '🔥 Jersey goes viral',
            'text': f"{star[1]}'s jersey is the hottest seller in the league this year.",
            'cash': amount}


def _tax_break(export, team, acct, k, season):
    amount = _m(k * random.uniform(4000, 8000))
    return {'title': '🏛️ City tax break',
            'text': f"{team['region']} gives the team a tax break to keep business downtown.",
            'cash': amount}


def _scandal(export, team, acct, k, season):
    return {'title': '📰 Front-office scandal',
            'text': 'A scandal in the front office hits the headlines. Fans are less excited this season (-5% fan interest).',
            'interest': -0.05}


def _buzz(export, team, acct, k, season):
    return {'title': '🎟️ City-wide buzz',
            'text': 'The whole city is talking about this team. +4% fan interest this season.',
            'interest': 0.04}


def _repair(export, team, acct, k, season):
    cost = _m(k * 10000)
    has_arena = econ.arena_level(acct) > 0
    risk = ('50% chance the arena loses 25% condition' if has_arena
            else '50% chance of closed sections all season (-5% fan interest)')
    hit = ({'condition': -0.25, 'text': 'Bad luck: the arena took damage and lost 25% condition.'} if has_arena
           else {'interest': -0.05, 'text': 'Bad luck: sections stay closed all season (-5% fan interest).'})
    return {'title': '🛠️ Arena repair emergency',
            'text': f"Inspectors found serious damage in the arena.",
            'choice': [
                {'label': f"Fix it now for {_money(cost)}", 'cash': -cost},
                {'label': f"Wait and hope ({risk})",
                 'risk': {'chance': 0.5, 'hit': hit, 'miss': {'text': 'Lucky: nothing bad happened.'}}},
            ]}


def _community(export, team, acct, k, season):
    cost = _m(k * 4000)
    return {'title': '🏀 Community courts',
            'text': f"{team['region']} asks the team to help pay for new youth basketball courts.",
            'choice': [
                {'label': f"Donate {_money(cost)} (+4% fan interest this season)", 'cash': -cost, 'interest': 0.04},
                {'label': 'Decline (-2% fan interest this season)', 'interest': -0.02},
            ]}


def _patch(export, team, acct, k, season):
    amount = _m(k * random.uniform(5000, 9000))
    return {'title': '👕 Jersey patch offer',
            'text': 'A company wants its logo on your jerseys for one season. Some fans hate it.',
            'choice': [
                {'label': f"Accept {_money(amount)} (-2% fan interest this season)", 'cash': amount, 'interest': -0.02},
                {'label': 'Decline (nothing changes)'},
            ]}


def _gala(export, team, acct, k, season):
    star = _star(export, team['tid'])
    cost = _m(k * 3000)
    return {'title': '🎤 Star\'s charity gala',
            'text': f"{star[1]} asks the team to fund his charity gala.",
            'choice': [
                {'label': f"Fund it for {_money(cost)} (+3% fan interest this season)", 'cash': -cost, 'interest': 0.03},
                {'label': 'Say no (he complains publicly, -3% fan interest this season)', 'interest': -0.03},
            ]}


def _injury(export, team, acct, k, season):
    star = _star(export, team['tid'])
    amount = _m(k * random.uniform(2000, 4000))
    return {'title': '🚑 Star injured',
            'text': f"{star[1]} goes down with an injury. Jersey sales fall and fans are gloomier "
                    f"(-{_money(amount)}, -4% fan interest this season).",
            'cash': -amount, 'interest': -0.04}


def _playoff_hype(export, team, acct, k, season):
    return {'title': '🏆 Playoff hype',
            'text': 'Last season\'s playoff run has the city fired up. +5% fan interest this season.',
            'interest': 0.05}


def _trade_demand(export, team, acct, k, season):
    star = _star(export, team['tid'])
    cost = _m(k * 5000)
    return {'title': '😤 Star wants out',
            'text': f"{star[1]} tells reporters he's unhappy and wants a trade.",
            'choice': [
                {'label': f"Smooth it over: {_money(cost)} in perks and promises", 'cash': -cost},
                {'label': 'Stand firm (the drama costs -4% fan interest this season)', 'interest': -0.04},
            ]}


def _tv_deal(export, team, acct, k, season):
    safe = _m(k * random.uniform(5000, 7000))
    big = _m(k * random.uniform(12000, 16000))
    return {'title': '📺 Local TV deal',
            'text': 'The local TV network wants to renegotiate your broadcast deal.',
            'choice': [
                {'label': f"Take the safe offer: {_money(safe)}", 'cash': safe},
                {'label': f"Hold out for more: 50% chance of {_money(big)}, 50% chance they walk away (nothing)",
                 'risk': {'chance': 0.5, 'hit': {'cash': big, 'text': f'Great call: the network paid {_money(big)}.'},
                          'miss': {'text': 'The network walked away. No new money this season.'}}},
            ]}


def _made_playoffs_last(team, season):
    for s in team.get('seasons', []) or []:
        if s.get('season') == season - 1:
            r = s.get('playoffRoundsWon', -1)
            return isinstance(r, int) and r >= 0
    return False


EVENTS = [
    # key, weight, condition
    ('viral', 2, lambda ex, t, a: (_star(ex, t['tid']) or (0,))[0] >= 65, _viral),
    ('taxbreak', 2, lambda ex, t, a: True, _tax_break),
    ('scandal', 2, lambda ex, t, a: True, _scandal),
    ('buzz', 2, lambda ex, t, a: econ.win_pct(t, ex['gameAttributes']['season']) >= 0.6, _buzz),
    ('repair', 3, lambda ex, t, a: True, _repair),
    ('community', 3, lambda ex, t, a: True, _community),
    ('patch', 2, lambda ex, t, a: True, _patch),
    ('gala', 2, lambda ex, t, a: (_star(ex, t['tid']) or (0,))[0] >= 62, _gala),
    ('injury', 2, lambda ex, t, a: (_star(ex, t['tid']) or (0,))[0] >= 65, _injury),
    ('playoffhype', 2, lambda ex, t, a: _made_playoffs_last(t, ex['gameAttributes']['season']), _playoff_hype),
    ('tradedemand', 2, lambda ex, t, a: (_star(ex, t['tid']) or (0,))[0] >= 65, _trade_demand),
    ('tvdeal', 2, lambda ex, t, a: True, _tv_deal),
]


def _money(k):
    m = round(k / 1000, 2)
    return f"{'-' if m < 0 else ''}${abs(m):,.2f}".rstrip('0').rstrip('.') + 'M'


def roll(export, team, acct, force=False, chance=EVENT_CHANCE):
    """Maybe create an event for this team (always, with force). Returns the event dict or None."""
    if not force and random.random() >= chance:
        return None
    options = [(key, w, build) for key, w, cond, build in EVENTS if cond(export, team, acct)]
    if not options:
        return None
    key, _, build = random.choices(options, weights=[o[1] for o in options])[0]
    season = export['gameAttributes']['season']
    ev = build(export, team, acct, econ.cap_scale(export), season)
    ev.update({'key': key, 'season': season, 'created': time.time()})
    return ev


def apply_effect(acct, season, effect, record):
    """Apply cash / interest / risk from an event or a chosen option. Returns extra result text."""
    note = ''
    if effect.get('cash'):
        record(acct, season, effect['cash'], effect.get('reason', 'event'))
    if effect.get('interest'):
        _add_mod(acct, season, effect['interest'], effect.get('reason', 'event'))
    risk = effect.get('risk')
    if risk:
        out = risk['hit'] if random.random() < risk['chance'] else risk.get('miss', {})
        if out.get('cash'):
            record(acct, season, out['cash'], effect.get('reason', 'event'))
        if out.get('interest'):
            _add_mod(acct, season, out['interest'], effect.get('reason', 'event'))
        if out.get('condition'):
            acct['condition'] = max(0.0, econ.condition(acct) + out['condition'])
        note = ' ' + out.get('text', '')
    return note.rstrip()


def expired(ev, season):
    return time.time() - ev.get('created', 0) > ANSWER_SECONDS or ev.get('season', season) < season
