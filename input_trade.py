from shared_info import serverExports
from shared_info import serversList
import pull_info
import basics
import discord
from data_dir import data_path
from discord.utils import get
import asyncio
import math
import shared_info
import random
async def input_trade(export, tradeData, message,actuallyinput = True):
    
    tradeData = {int(k): v for k, v in tradeData.items()}
    players = export['players']
    teams = export['teams']
    events = export['events']
    picks = export['draftPicks']
    #to start, let's just move the assets to their proper places
    #create this list again - tid, otherTid
    teamOne = None
    teamTwo = None
    for team, assets in tradeData.items():
        if teamOne == None:
            teamOne = int(team)
        else:
            teamTwo = int(team)
    tradeTeams = [[teamOne, teamTwo], [teamTwo, teamOne]]
    highestOvr = 0 #for making the news feed score
    dpids = []
    pids = [] #for the event
    moves = [] #for -veto
    if actuallyinput:
        for tid, otherTid in tradeTeams:
            if tid is None or tid not in tradeData:
                continue
            for a in tradeData[tid]:
                #move these assets to the other team
                if a['type'] == 'draftPick': #draft pick
                    dpids.append(int(a['id']))
                    try:
                        import protections
                        moves.append({'type': 'draftPick', 'id': int(a['id']), 'from': tid, 'to': otherTid,
                                      'descrip': a.get('descrip', ''),
                                      'protection': protections.get(message.guild.id, a['id'])})
                    except Exception:
                        moves.append({'type': 'draftPick', 'id': int(a['id']), 'from': tid, 'to': otherTid, 'descrip': a.get('descrip', '')})
                    for dp in picks:
                        if dp['dpid'] == int(a['id']):
                            dp['tid'] = otherTid
                    try:
                        import protections
                        protections.save_from_trade(message.guild.id, export, a, otherTid)
                    except Exception as e:
                        print(f"pick protection not saved: {e}")
                if a['type'] == 'player': #player
                    pids.append(int(a['id']))
                    for p in players:
                        if p['pid'] == int(a['id']):
                            if p['ratings'][-1]['ovr'] > highestOvr:
                                highestOvr = p['ratings'][-1]['ovr']
                            p['tid'] = otherTid
                            p['ptModifier'] = 1 #reset
                            transaction = {
                                "season": export['gameAttributes']['season'],
                                "phase": export['gameAttributes']['phase'],
                                "tid": otherTid,
                                "fromTid": tid,
                                "type": "trade"}
                            try:
                                p['transactions'].append(transaction)
                            except:
                                p['transactions'] = []
                                p['transactions'].append(transaction)
                            tradedAwayValue = 0
                            for t in teams:
                                if t['tid'] == tid:
                                    value = 1 / (1 + math.exp(-(30 * ((p['valueNoPot']/100) - 0.47))))
                                    if len(t['seasons']) > 0:
                                        t['seasons'][-1]['numPlayersTradedAway'] += value
                                        tradedAwayValue = value
                            moves.append({'type': 'player', 'id': int(a['id']), 'from': tid, 'to': otherTid,
                                          'descrip': a.get('descrip', ''), 'tradedAwayValue': tradedAwayValue})
        #now we'll make the event
        newEvent = {
            "type": "trade",
            "pids": pids,
            "tids": [teamTwo, teamOne],
            "dpids": dpids,
            "score": highestOvr - 50,
            "season": export['gameAttributes']['season'],
            "phase": export['gameAttributes']['phase'],
            "eid": events[-1]['eid']+1,
            "teams": []
        }
        for team, assets in tradeData.items():
            assetList = []
            for a in assets:
                assetDict = None
                if a['type'] == 'player':
                    matchedPlayer = None
                    ratingsIndex = 0
                    statsIndex = 0
                    for p in players:
                        if p['pid'] == int(a['id']):
                            matchedPlayer = p
                            ratingsIndex = len(p['ratings']) - 1
                            statsIndex = len(p['stats']) - 1
                    if matchedPlayer is None:
                        continue
                    assetDict = {
                        "name": a['descrip'],
                        "pid": a['id'],
                        "ratingsIndex": ratingsIndex,
                        "statsIndex": statsIndex,
                        "contract": matchedPlayer['contract']
                    }
                if a['type'] == 'draftPick':
                    pickSeason = None
                    pickRound = None
                    pickOrigTid = None
                    for dp in picks:
                        if dp['dpid'] == int(a['id']):
                            pickSeason = dp['season']
                            pickRound = dp['round']
                            pickOrigTid = dp['originalTid']
                    if pickSeason is None:
                        continue
                    assetDict = {
                        "dpid": a['id'],
                        "season": pickSeason,
                        "round": pickRound,
                        "originalTid": pickOrigTid
                    }
                if assetDict is not None:
                    assetList.append(assetDict)
            newEvent['teams'].append({
                "assets": assetList
            })
        events.append(newEvent)
    #done! now send the transaction to channel
    text = '>>> **Trade**' + '\n' + '---' + '\n'
    teamNum = 0
    print(tradeData)
    for team, assets in tradeData.items():
        teamNum += 1
        for t in teams:
            if t['tid'] == int(team):
                teamName = t['region'] + ' ' + t['name']
                abbrev = t['abbrev']
        teamText = basics.team_mention(message, teamName, abbrev)
        if teamNum == 1:
            line = f"The {teamText} trade "
        if teamNum == 2:
            line += f" to the {teamText} for "
        added = 0
        for a in assets:
            if a['type'] == 'player':
                assetText = f"**{a['descrip']}**"
            if a['type'] == 'draftPick':
                assetText = f"a {a['descrip']}"
            added += 1
            if added == 1:
                line += assetText
            else:
                if added == len(assets):
                    line += f" and {assetText}"
                else:
                    line += f', {assetText}'
        if added == 0:
            if random.random() < 0.25:
                line += "cash considerations"
            elif random.random() < 0.25:
                line += "a bag of chips"
            elif random.random() < 0.5:
                names = []
                for p in players:
                    for r in p['ratings']:
                        if r['ovr'] > 65:
                            names.append(p['firstName']+" "+p['lastName'])
                if len(names) > 0:
                    line += "an autographed "+random.sample(names,1)[0] +" jersey"
                else:
                    line += "an autographed jersey"
            elif random.random() < 0.75:
                line += "weekly sales and marketing lessons"
            else:
                line += " nothing"
        if teamNum == 2:
            line += '.'
    text += line + '\n' + '---'
    
    errorSent = False
    channelId = int(str(serversList[str(message.guild.id)]['tradeannouncechannel']).replace('<#', '').replace('>', ''))
    channel = shared_info.bot.get_channel(channelId)
    if isinstance(channel, discord.TextChannel):
        # Send the message to the channel
        await channel.send(text)
    else:
        if errorSent == False:
            message.channel.send('Your trade channel is invalid, so signings were not sent. The trade was still executed.')
            errorSent = True
    

    #update export
    if actuallyinput:
        # remember the trade so mods can -veto it
        try:
            import time as _time
            log = serversList[str(message.guild.id)].setdefault('tradelog', [])
            log.append({'eid': newEvent['eid'], 'season': export['gameAttributes']['season'],
                        'phase': export['gameAttributes']['phase'], 'time': _time.time(),
                        'tids': [teamOne, teamTwo], 'moves': moves, 'text': text})
            del log[:-50]
        except Exception as e:
            print(f"trade not logged for veto: {e}")
        await basics.save_db(export, data_path(f'exports/{message.guild.id}-export.json'))
        await basics.save_db(serversList)
    return newEvent['eid']
