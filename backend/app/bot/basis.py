"""Testnet cash-and-carry. Persist each order intent before touching the exchange."""
from datetime import timedelta
from decimal import Decimal, ROUND_DOWN, ROUND_UP
import secrets

from sqlalchemy import select
from app.config import settings
from app.exchanges import bybit as api, ExchangeError
from app.models import BotTrade, BotEvent

D = Decimal
ZERO = D(0)
FINAL = {'Filled', 'Cancelled', 'PartiallyFilledCanceled', 'Rejected', 'Deactivated'}


def d(value):
    return D(str(value or 0))


def step(value, unit, up=False):
    return (value/unit).to_integral_value(rounding=ROUND_UP if up else ROUND_DOWN)*unit


def fmt(value):
    return format(value, 'f')


def save(db, trade, **changes):
    trade.signal = {**trade.signal, **changes}
    db.commit()


def event(db, uid, kind, message):
    db.add(BotEvent(user_id=uid, kind=kind, message=message, data={}))


def quotes(category):
    rows = api._public('/v5/market/tickers', {'category': category})['list']
    return {r['symbol']: r for r in rows if r['symbol'].endswith('USDT') and
            0 < d(r.get('bid1Price')) <= d(r.get('ask1Price')) and
            min(d(r.get(k)) for k in ('bid1Size','ask1Size','turnover24h')) > 0}


def instruments(category):
    args = {'category': category}
    result = {}
    while True:
        page = api._public('/v5/market/instruments-info', args)
        for r in page['list']:
            if r['status'] == 'Trading' and r['quoteCoin'] == 'USDT' and (
                category == 'spot' or r.get('contractType') == 'LinearPerpetual'):
                result[r['symbol']] = r
        cursor = page.get('nextPageCursor')
        if not cursor:
            return result
        args['cursor'] = cursor


def scan(engine, db):
    if api._site() != 'testnet':
        raise ExchangeError('Spot–perpetual execution requires Bybit testnet.')
    if not hasattr(engine,'basis_rules') or engine.clock()-engine.basis_rules_at > 3600:
        engine.basis_rules = (instruments('spot'), instruments('linear'))
        engine.basis_rules_at = engine.clock()
    spot, perp = quotes('spot'), quotes('linear')
    sr, pr = engine.basis_rules
    universe = [s for s in spot.keys() & perp.keys() & sr.keys() & pr.keys()
                if sr[s]['baseCoin'] == pr[s]['baseCoin']]
    universe.sort(key=lambda s:min(d(spot[s]['turnover24h']),d(perp[s]['turnover24h'])), reverse=True)
    universe = universe[:min(100,settings.bot_universe_size)]
    candidates = []
    for s in universe:
        gap = d(perp[s]['bid1Price']) / d(spot[s]['ask1Price']) - 1
        if gap > 0:
            candidates.append((gap,s))
    event(db,None,'scan',f'Spot + perpetual: {len(universe)}/{settings.bot_universe_size} eligible pairs; {len(candidates)} positive entry spreads before costs.')
    return sorted(candidates, reverse=True),spot,perp


def fee(key,secret,cat,s):
    rows = api._get('/v5/account/fee-rate',key,secret,{'category':cat,'symbol':s})['list']
    rate = D(rows[0]['takerFeeRate'])
    if not ZERO <= rate < D('.02'):
        raise ExchangeError('Invalid fee quote.')
    return rate


def book(cat,s):
    r = api._public('/v5/market/orderbook',{'category':cat,'symbol':s,'limit':1},timeout=2)
    if not r.get('a') or not r.get('b'):
        raise ExchangeError(f'{s}: empty {cat} book.')
    return tuple(map(d, r['b'][0][:2] + r['a'][0][:2]))


def enter(engine,db,bot,market):
    candidates,_,perps = market
    if not candidates: return
    conn,key,secret = engine.keys(db,bot.user_id)
    busy = {r['symbol'] for r in api.open_positions(key,secret)}
    equity,available = api.trading_balance(key,secret)
    budget = min(d(settings.bot_basis_leg_usdt),d(available)/3,d(equity)*d(settings.bot_margin_percent)/100)
    for gap,s in candidates:
        if s in busy or gap < D('.002'): continue
        sr,pr = (rs[s]['lotSizeFilter'] for rs in engine.basis_rules)
        fs,fp = fee(key,secret,'spot',s),fee(key,secret,'linear',s)
        bid,_,ask,depth = book('spot',s)
        pb,pdepth,pa,_ = book('linear',s)
        # Model convergence including four taker fees, current exit spreads and adverse funding.
        friction = 2*(fs+fp)+(ask-bid)/ask+(pa-pb)/pb+max(ZERO,-d(perps[s].get('fundingRate')))
        if pb/ask-1 < friction+D('.002'): continue
        unit,spot_step = d(pr['qtyStep']),d(sr['basePrecision'])
        qty = step(min(budget/ask,pdepth,depth*(1-fs)),unit)
        gross = step(qty/(1-fs),spot_step,True)
        if qty < d(pr['minOrderQty']) or gross > depth or qty*pb < d(pr.get('minNotionalValue')) or gross*ask < d(sr['minOrderAmt']): continue
        # No mixing with manual orders which could create a netted perpetual position.
        if api._get('/v5/order/realtime',key,secret,{'category':'linear','symbol':s})['list']: continue
        state = dict(strategy='spot_perp', phase='short_entry',spot_step=fmt(spot_step),spot_min=sr['minOrderAmt'],
                     spot_cap=fmt(ask),short_floor=fmt(pb),gross=fmt(gross),planned=fmt(qty),fs=fmt(fs),fp=fmt(fp),
                     target_gap=fmt(friction),orders=[],spot_qty='0',short_qty='0',cash='0',funding_rate=perps[s].get('fundingRate','0'))
        t = BotTrade(user_id=bot.user_id,exchange_name=conn.exchange_name,network='testnet',symbol=s,side='Sell',
                     qty=float(qty),leverage=1,margin=float(gross*ask),entry_price=float(pb),take_profit=0,stop_loss=0,
                     status='pending',order_link_id='basis-'+secrets.token_hex(9),signal=state,opened_at=engine.now())
        api.set_leverage(key,secret,s,1)
        db.add(t); db.commit()
        advance(engine,db,bot,t,key,secret)
        return


def order_spec(t):
    a=t.signal; phase=a['phase']
    cat,side,qty,price = {
        'short_entry':('linear','Sell',a['planned'],a['short_floor']),
        'spot_entry':('spot','Buy',a['gross'],a['spot_cap']),
        'short_exit':('linear','Buy',a['short_qty'],None),
        'spot_exit':('spot','Sell',fmt(step(d(a['spot_qty']),d(a['spot_step']))),None),
    }[phase]
    body=dict(category=cat,symbol=t.symbol,side=side,qty=qty,orderType='Limit' if price else 'Market',
              orderLinkId=f'{t.order_link_id}-{len(a["orders"])}')
    if price: body.update(timeInForce='FOK',price=price)
    if cat=='spot': body['isLeverage']=0
    else: body.update(positionIdx=0,reduceOnly=phase=='short_exit')
    return body


def lookup(body,key,secret):
    args={k:body[k] for k in ('category','symbol','orderLinkId')}
    for endpoint in ('realtime','history'):
        for r in api._get('/v5/order/'+endpoint,key,secret,args)['list']:
            if r.get('orderLinkId')==args['orderLinkId']: return r
    return None


def advance(engine,db,bot,t,key,secret):
    a=t.signal; phase=a['phase']
    if phase=='hedged':
        aged=engine.now()-t.opened_at >= timedelta(minutes=settings.bot_max_hold_minutes or 120)
        if not (bot.close_positions or aged):
            bid,_,_,_=book('spot',t.symbol)
            _,_,ask,_=book('linear',t.symbol)
            est=d(a['cash'])+d(a['spot_qty'])*bid*(1-d(a['fs']))-d(a['short_qty'])*ask*(1+d(a['fp']))
            if -d(t.margin)*D('.015') < est < d(t.margin)*D('.002'): return
        t.status='closing'
        save(db,t,phase='short_exit',exit_trigger='stop' if bot.close_positions else 'time' if aged else 'net spread exit')
        a=t.signal; phase=a['phase']
    if phase=='spot_entry' and (bot.close_positions or engine.now()-t.opened_at>timedelta(seconds=45)) and not a.get('intent'):
        t.status='closing'; save(db,t,phase='short_exit',exit_trigger='hedge timeout'); a=t.signal; phase=a['phase']
    body=a.get('intent')
    if body:
        row=lookup(body,key,secret)
        if not row:
            # An ambiguous submission is never blindly repeated or replaced.
            raise ExchangeError(f'{t.symbol}: waiting for Bybit to reconcile {body["orderLinkId"]}.')
    else:
        body=order_spec(t)
        save(db,t,intent=body)
        try:
            api._post('/v5/order/create',key,secret,body)
        except ExchangeError as err:
            if not err.code or err.code in (10000,10016,10014,110072): raise
            if phase.endswith('exit'):
                save(db,t,intent=None)
                raise
            row={'orderStatus':'Rejected','cumExecQty':'0','cumExecValue':'0','rejectReason':err.message}
        else:
            row=lookup(body,key,secret)
    if not row or row['orderStatus'] not in FINAL: return
    qty=d(row.get('cumExecQty')); value=d(row.get('cumExecValue'))
    base=t.symbol[:-4]; fees=row.get('cumFeeDetail') or {}
    if qty and not fees:
        args = dict(category=body['category'], orderLinkId=body['orderLinkId'], limit=100)
        fills = {f['execId']:f for f in api._pages('/v5/execution/list',key,secret,args)
                 if f.get('orderLinkId')==body['orderLinkId'] and f.get('execType')=='Trade'}
        if sum(d(f['execQty']) for f in fills.values())==qty:
            for f in fills.values():
                currency = f.get('feeCurrency') or ('USDT' if body['category']=='linear' else None)
                if not currency or f.get('execFee') in (None,''):
                    raise ExchangeError(f'{t.symbol}: waiting for exchange execution fees.')
                fees[currency]=fmt(d(fees.get(currency))+d(f['execFee']))
    if qty and (not value or not isinstance(fees,dict) or not fees):
        raise ExchangeError(f'{t.symbol}: waiting for confirmed execution value and fee currency.')
    if set(fees)-{base,'USDT'}: raise ExchangeError(f'{t.symbol}: unexpected fee currency.')
    cash=d(t.signal['cash'])+(value if body['side']=='Sell' else -value)-d(fees.get('USDT'))
    short=d(t.signal['short_qty']); spot=d(t.signal['spot_qty'])
    if body['category']=='linear': short += qty if body['side']=='Sell' else -qty
    else: spot += (qty if body['side']=='Buy' else -qty)-d(fees.get(base))
    orders=t.signal['orders']+[dict(link=body['orderLinkId'],phase=phase,status=row['orderStatus'],qty=fmt(qty),value=fmt(value),fees=fees)]
    changes=dict(intent=None,orders=orders,cash=fmt(cash),short_qty=fmt(short),spot_qty=fmt(spot))
    if phase=='short_entry' and qty==0:
        event(db,t.user_id,'order_cancelled',f'{t.symbol}: perpetual entry did not fill.')
        db.delete(t);db.commit();return
    if phase=='short_entry':
        t.entry_price=float(value/qty); t.qty=float(qty)
        changes['phase']='spot_entry' if qty==d(t.signal['planned']) else 'short_exit'
    elif phase=='spot_entry':
        if spot>=short and qty:
            t.status='open';changes['phase']='hedged'
            event(db,t.user_id,'trade_opened',f'{t.symbol}: spot long + perpetual short filled.')
        else:
            t.status='closing';changes.update(phase='short_exit',exit_trigger='incomplete hedge')
    elif phase=='short_exit' and qty:
        t.exit_price=float(value/qty)
    if phase.endswith('exit'):
        if short>0: changes['phase']='short_exit'
        elif step(spot,d(t.signal['spot_step']))*d(t.entry_price)>=d(t.signal['spot_min']):
            changes['phase']='spot_exit'
        else:
            t.status='closed';t.closed_at=engine.now();t.exit_reason='spread_exit'
            # Cash after both legs and fees. Value residual dust at zero. Add exchange funding separately.
            funding=ZERO
            for r in api._pages('/v5/account/transaction-log',key,secret,dict(category='linear',type='SETTLEMENT',
                    startTime=int(t.opened_at.timestamp()*1000),endTime=int(t.closed_at.timestamp()*1000),limit=50)):
                if r.get('symbol')==t.symbol: funding+=d(r.get('funding'))
            changes['funding']=fmt(funding);t.pnl=float(cash+funding)
            event(db,t.user_id,'trade_closed',f'{t.symbol}: spread closed, {t.pnl:+.4f} USDT.')
    save(db,t,**changes)
    if phase=='spot_entry' and t.status=='open':
        engine.notify(db,t.user_id,f'SM7X hedged {t.symbol}: spot long and perpetual short.')
    if t.status=='closed':
        engine.notify(db,t.user_id,f'SM7X closed {t.symbol} spread: {t.pnl:+.4f} USDT.')
    # Hedge or flatten immediately after a confirmed leg rather than waiting for another scan.
    if phase in ('short_entry','spot_entry') and t.signal['phase']!='hedged':
        advance(engine,db,bot,t,key,secret)


def cycle(engine,db,bots):
    if api._site()!='testnet': raise ExchangeError('Spot–perpetual mode is testnet only.')
    market=None
    if bots and engine.clock()>=getattr(engine,'basis_next_scan',0):
        engine.basis_next_scan=engine.clock()+30
        market=engine.guard(db,None,scan,engine,db)
    for bot in bots:
        trades=db.scalars(select(BotTrade).where(BotTrade.user_id==bot.user_id,BotTrade.status.in_(('pending','open','closing')))).all()
        if any(t.signal.get('strategy')!='spot_perp' for t in trades):
            if any(t.signal.get('strategy')=='spot_perp' for t in trades):
                raise ExchangeError('Mixed strategies require reconciliation.')
            engine.guard(db,bot,engine.manage,db,bot)
        elif trades:
            _,key,secret=engine.keys(db,bot.user_id)
            for t in trades: engine.guard(db,bot,advance,engine,db,bot,t,key,secret)
        elif bot.status=='stopping':
            bot.status='stopped';bot.stopped_at=engine.now();bot.close_positions=False;db.commit()
        elif market:
            engine.guard(db,bot,enter,engine,db,bot,market)
        if bot.status=='running': engine.guard(db,bot,engine.daily_summary,db,bot)
