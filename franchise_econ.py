"""Franchise economy: income, arena, ticket prices, luxury tax, salary floor, revenue sharing.

All money is in thousands (like BBGM contracts). Every amount is scaled to the league's
salary cap (a $140M cap = scale 1.0) and by the server's revenue scale (default 1.0),
so the economy fits any league.

Income per home game, recalculated every time it's collected from the current export:
  tickets    = attendance x ticket price
               attendance grows with hype, win %, market size, star players and arena upgrades,
               and drops when the ticket price is above normal. Capped by arena capacity.
  local TV   = bigger markets earn more
  merch      = star players and market size
national TV  = the same for every team, per game played (home or away)
playoffs     = sold-out home games at a premium price, plus local TV

Collection is incremental: each team remembers how many games it was already paid for this
season, so running it again (or loading a new export) only pays for new games.
"""
import math

BASE_CAP = 140000            # $140M cap -> scale 1.0
BASE_PRICE = 85              # normal ticket price in dollars at scale 1.0
BASE_CAPACITY = 18000
NATIONAL_TV_SEASON = 50000   # $50M per team per season at scale 1.0
PLAYOFF_PREMIUM = 1.6        # playoff tickets cost this much more

# Arena upgrades, bought in order. cost in $M at scale 1.0.
#   interest  : more fans want tickets
#   premium   : fans accept higher prices (raises the team's normal ticket price)
#   merch / localtv : % boost to that income
#   capacity  : extra seats
# Every upgrade's bonus is multiplied by the arena's condition (100% when maintained).
ARENA_TIERS = [
    {'key': 'seats', 'name': 'Premium seating', 'cost': 25,
     'interest': 0.02, 'premium': 0.08, 'merch': 0.0, 'localtv': 0.0, 'capacity': 0},
    {'key': 'court', 'name': 'New court & locker rooms', 'cost': 20,
     'interest': 0.03, 'premium': 0.04, 'merch': 0.10, 'localtv': 0.0, 'capacity': 0},
    {'key': 'jumbotron', 'name': 'Jumbotron & fan experience', 'cost': 30,
     'interest': 0.03, 'premium': 0.05, 'merch': 0.20, 'localtv': 0.05, 'capacity': 500},
    {'key': 'arena', 'name': 'Brand new arena', 'cost': 120,
     'interest': 0.06, 'premium': 0.15, 'merch': 0.25, 'localtv': 0.15, 'capacity': 2000},
]
UPKEEP_RATE = 0.05        # 5% of what was spent on upgrades, every season
CONDITION_LOSS = 0.25     # condition lost in a season the team can't pay upkeep
REPAIR_RATE = 0.40        # full repair from 0% costs 40% of what the upgrades cost


# ------------------------------------------------------------------ inputs
def scale(export, fr):
    cap = export['gameAttributes'].get('salaryCap', BASE_CAP) or BASE_CAP
    return (cap / BASE_CAP) * float(fr.get('revenuescale', 1.0))


def cap_scale(export):
    cap = export['gameAttributes'].get('salaryCap', BASE_CAP) or BASE_CAP
    return cap / BASE_CAP


def default_price(export):
    return round(BASE_PRICE * cap_scale(export))


def season_row(team, season):
    for s in reversed(team.get('seasons', []) or []):
        if s.get('season') == season:
            return s
    return None


def win_pct(team, season):
    s = season_row(team, season)
    if s is None or (s.get('won', 0) + s.get('lost', 0)) == 0:
        s = season_row(team, season - 1)
    if s is None:
        return 0.5
    gp = s.get('won', 0) + s.get('lost', 0) + s.get('tied', 0)
    return (s.get('won', 0) + 0.5 * s.get('tied', 0)) / gp if gp else 0.5


def hype(team, season):
    s = season_row(team, season) or season_row(team, season - 1)
    h = s.get('hype') if s else None
    return h if isinstance(h, (int, float)) else 0.5


def market(export, team):
    """0 = smallest market in the league, 1 = biggest (by BBGM population rank)."""
    active = [t for t in export['teams'] if not t.get('disabled')]
    pop = team.get('pop', 0)
    higher = sum(1 for t in active if t.get('pop', 0) > pop)
    ties = sum(1 for t in active if t.get('pop', 0) == pop)
    rank = higher + (ties + 1) / 2
    n = len(active)
    return (n - rank) / max(1, n - 1)


def star_power(export, tid):
    """Sum of star value on the roster: a 70 OVR star counts 2.25, a 60 OVR 0.25, role players ~0."""
    total = 0.0
    for p in export['players']:
        if p['tid'] == tid and p.get('ratings'):
            ovr = p['ratings'][-1].get('ovr', 0)
            total += (max(0, ovr - 55) / 10) ** 2
    return total


def games(team, season):
    """(regular season games played, home games, playoff games) from the export."""
    gp = 0
    pgp = 0
    for st in team.get('stats', []) or []:
        if st.get('season') == season:
            if st.get('playoffs'):
                pgp = st.get('gp', 0)
            else:
                gp = st.get('gp', 0)
    s = season_row(team, season)
    if s is not None and not gp:
        gp = s.get('won', 0) + s.get('lost', 0) + s.get('tied', 0) + s.get('otl', 0)
    home = s.get('gpHome') if s is not None else None
    if not isinstance(home, int):
        home = gp // 2
    return gp, home, pgp


# ------------------------------------------------------------------ model
def arena_level(acct):
    return int(acct.get('arena', 0))


def condition(acct):
    c = acct.get('condition', 1.0)
    return max(0.0, min(1.0, c if isinstance(c, (int, float)) else 1.0))


def arena_bonus(acct, key):
    """Sum of a bonus over the built upgrades, scaled by condition."""
    return condition(acct) * sum(t[key] for t in ARENA_TIERS[:arena_level(acct)])


def built_cost(export, acct):
    """What the built upgrades cost (thousands), at this league's scale."""
    return sum(t['cost'] for t in ARENA_TIERS[:arena_level(acct)]) * 1000 * cap_scale(export)


def upkeep(export, acct):
    return built_cost(export, acct) * UPKEEP_RATE


def repair_cost(export, acct):
    return built_cost(export, acct) * REPAIR_RATE * (1 - condition(acct))


def arena_capacity(acct):
    return BASE_CAPACITY + int(arena_bonus(acct, 'capacity'))


def team_normal_price(export, acct):
    """League normal price, raised by the arena's premium upgrades."""
    return round(default_price(export) * (1 + arena_bonus(acct, 'premium')))


def ticket_price(export, acct):
    return acct.get('ticketprice') or team_normal_price(export, acct)


def season_interest_mod(acct, season):
    """Temporary fan-interest changes from this season's events."""
    return sum(m.get('interest', 0) for m in acct.get('mods', []) if m.get('season') == season)


def per_game(export, fr, team, acct, playoff=False):
    """Projected income from one home game: dict of thousands + attendance."""
    season = export['gameAttributes']['season']
    k = scale(export, fr)
    m = market(export, team)
    star = star_power(export, team['tid'])
    interest = (0.55 + 0.25 * hype(team, season) + 0.2 * win_pct(team, season) + 0.1 * m
                + 0.03 * min(star, 6) + arena_bonus(acct, 'interest') + season_interest_mod(acct, season))
    price = ticket_price(export, acct)
    normal = team_normal_price(export, acct)
    ratio = normal / price if price > 0 else 1
    price_factor = ratio ** (1.3 if price > normal else 0.5)
    capacity = arena_capacity(acct)
    if playoff:
        attendance = capacity
        tickets = attendance * price * PLAYOFF_PREMIUM / 1000
    else:
        attendance = int(max(0, min(capacity, 20500 * interest * price_factor)))
        tickets = attendance * price / 1000
    tickets *= float(fr.get('revenuescale', 1.0))
    return {
        'attendance': attendance,
        'tickets': tickets,
        'localtv': k * (250 + 900 * m) * (1 + arena_bonus(acct, 'localtv')),
        'merch': 0 if playoff else k * (80 + 40 * min(star, 8) + 80 * m) * (1 + arena_bonus(acct, 'merch')),
    }


def national_tv_per_game(export, fr):
    n = export['gameAttributes'].get('numGames', 82)
    if isinstance(n, list):
        n = n[-1].get('value', 82)
    return scale(export, fr) * NATIONAL_TV_SEASON / max(1, n)


def collect_team(export, fr, team, acct):
    """Income for games played since the last collection. Returns (dict of totals, info) and
    updates the team's game counters. Doesn't touch cash."""
    season = export['gameAttributes']['season']
    gp, home, pgp = games(team, season)
    c = acct.get('collected') or {}
    if c.get('season') != season:
        c = {'season': season, 'gp': 0, 'home': 0, 'pgp': 0}
    new_gp = max(0, gp - c['gp'])
    new_home = max(0, home - c['home'])
    new_pgp = max(0, pgp - c['pgp'])
    new_phome = (new_pgp + 1) // 2 if new_pgp else 0
    out = {'tickets': 0.0, 'localtv': 0.0, 'merch': 0.0, 'nationaltv': 0.0, 'playoffs': 0.0}
    att = 0
    if new_home:
        g = per_game(export, fr, team, acct)
        out['tickets'] = g['tickets'] * new_home
        out['localtv'] = g['localtv'] * new_home
        out['merch'] = g['merch'] * new_home
        att = g['attendance']
    if new_gp:
        out['nationaltv'] = national_tv_per_game(export, fr) * new_gp
    if new_phome:
        g = per_game(export, fr, team, acct, playoff=True)
        out['playoffs'] = (g['tickets'] + g['localtv']) * new_phome
    acct['collected'] = {'season': season, 'gp': max(gp, c['gp']), 'home': max(home, c['home']),
                         'pgp': max(pgp, c['pgp'])}
    info = {'home': new_home, 'gp': new_gp, 'phome': new_phome, 'attendance': att}
    return out, info


LABELS = {'tickets': 'ticket sales', 'localtv': 'local TV', 'merch': 'merchandise',
          'nationaltv': 'national TV', 'playoffs': 'playoff gates'}


# ------------------------------------------------------------------ season rules
def tax_line(export):
    ga = export['gameAttributes']
    return ga.get('luxuryPayroll') or ga.get('salaryCap', BASE_CAP) * 1.2


def tax_rate(export):
    return export['gameAttributes'].get('luxuryTax', 1.5) or 1.5


def salary_floor(export):
    ga = export['gameAttributes']
    return ga.get('minPayroll') or ga.get('salaryCap', BASE_CAP) * 0.75


# ------------------------------------------------------------------ practice facility
# Bought in order, with upkeep and condition like the arena. Once per season (-facilityprogs),
# players on the team who had a good season get a small ratings boost.
#   good season  = 20+ games, 15+ minutes per game, PER 15+
#   great season = the same with PER 20+
FACILITY_TIERS = [
    {'name': 'Upgraded training center', 'cost': 15, 'good': 1, 'great': 1},
    {'name': 'Sports science lab', 'cost': 25, 'good': 1, 'great': 2},
    {'name': 'Elite performance center', 'cost': 40, 'good': 2, 'great': 3},
]
GOOD_PER = 15
GREAT_PER = 20
MIN_GP = 20
MIN_MPG = 15
MAX_AGE = 32              # older players don't get facility boosts
DEV_ATTRS = ['stre', 'spd', 'jmp', 'endu', 'ins', 'dnk', 'ft', 'fg', 'tp', 'oiq', 'diq', 'drb', 'pss', 'reb']


def facility_level(acct):
    return int(acct.get('facility', 0))


def facility_condition(acct):
    c = acct.get('fcondition', 1.0)
    return max(0.0, min(1.0, c if isinstance(c, (int, float)) else 1.0))


def facility_built_cost(export, acct):
    return sum(t['cost'] for t in FACILITY_TIERS[:facility_level(acct)]) * 1000 * cap_scale(export)


def facility_upkeep(export, acct):
    return facility_built_cost(export, acct) * UPKEEP_RATE


def facility_repair_cost(export, acct):
    return facility_built_cost(export, acct) * REPAIR_RATE * (1 - facility_condition(acct))


def season_line(p, season):
    """Combined regular-season stats for a player (handles mid-season trades)."""
    gp = mins = per_w = 0
    for st in p.get('stats', []) or []:
        if st.get('season') == season and not st.get('playoffs'):
            g = st.get('gp', 0) or 0
            gp += g
            mins += st.get('min', 0) or 0
            per_w += (st.get('per', 0) or 0) * g
    if not gp:
        return None
    return {'gp': gp, 'mpg': mins / gp, 'per': per_w / gp}


def facility_points(acct, line):
    """Boost points for one player's season, scaled by facility condition. 0 if not a good season."""
    lvl = facility_level(acct)
    if not lvl or line is None or line['gp'] < MIN_GP or line['mpg'] < MIN_MPG or line['per'] < GOOD_PER:
        return 0, ''
    tier = FACILITY_TIERS[lvl - 1]
    great = line['per'] >= GREAT_PER
    pts = (tier['great'] if great else tier['good']) * facility_condition(acct)
    whole = int(pts)
    import random
    if random.random() < pts - whole:
        whole += 1
    return whole, 'great' if great else 'good'
