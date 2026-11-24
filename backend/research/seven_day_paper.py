"""Forward-only paired Demo simulation, using the production scanner's public signals."""
import json
import logging
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine, text
from app.bot import risk_exits, strategy
from app.exchanges import bybit

UTC = timezone.utc
START = datetime.fromisoformat(os.environ['PAPER_START']).timestamp()
END = START + 7 * 86400
STATE = Path(os.environ['PAPER_DIR'])
SEED = float(os.environ['PAPER_EQUITY'])
FEE, MAKER, SLIP = .00055, .00022, .0015
BOOKS = ('control', 'filter')
db = sqlite3.connect(STATE / 'paper.sqlite')
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS scans(id integer primary key, observed real, age real, candidates integer);
CREATE TABLE IF NOT EXISTS decisions(scan integer, book text, symbol text, observed real, reason text, data text,
 primary key(scan,book,symbol));
CREATE TABLE IF NOT EXISTS orders(id integer primary key, book text, symbol text, status text,
 submitted real, filled real, closed real, exit real, reason text, pnl real, data text);
CREATE TABLE IF NOT EXISTS gaps(start real,end real);
CREATE TABLE IF NOT EXISTS heartbeat(id integer primary key, at real);
""")
pg = create_engine(os.environ['DATABASE_URL'], pool_pre_ping=True,
                   connect_args={'options':'-c default_transaction_read_only=on'})
log = logging.getLogger('paper')


def candidate(s, rule, equity):
    e, side, atr = s['price'], s['side'], s['atr']
    def stop(floor):
        return risk_exits.structural_stop(side,e,atr,s['structure_stop'],rule['tick'],floor,1)
    sizing_stop = stop(1.2)
    sl = stop(risk_exits.volatility_floor_percent(e, atr, 1.2))
    pol = risk_exits.policy_snapshot(atr,sl,.15,.02,'risk_reward_v2')
    pol.update(trail_gap_cap_percent=.05,trail_lock_percent=.05)
    pol = risk_exits.fit_spot_reward(side,e,FEE,rule['tick'],pol,s['target_limit'])
    plan = risk_exits.plan(side,e,FEE,rule['tick'],pol)
    lev = min(15,rule['max_leverage'])
    qty = bybit.floor_to_step(min(equity*.05/(1/lev+FEE)/e,rule['max_market_qty'],
              equity*.0025/strategy.stop_loss_cost(e,sizing_stop,FEE,.15)),rule['qty_step'])
    data = dict(side=side, entry=e, qty=qty, policy=pol, tick=rule['tick'], plan=plan,
                ratio=e*.0005/plan['unit_risk'],estimated_loss=qty*plan['unit_risk'],
                planned_lock=qty*e*.0005, steps=0, best=None)
    if not risk_exits.has_target_room(side,plan['target'],s['target_limit']):
        return data,'target_room'
    if abs(e-sl)/e>.025 or qty<rule['min_qty'] or qty*e<rule['min_notional']:
        return data,'size_or_stop'
    return data,None


def manage(now, quotes):
    for row in db.execute("SELECT * FROM orders WHERE status IN ('pending','open')").fetchall():
        d = json.loads(row['data'])
        long = d['side']=='Buy'
        sign = 1 if long else -1
        q = quotes.get(row['symbol'])
        if row['status']=='pending' and now-row['submitted']>=180:
            db.execute("UPDATE orders SET status='expired' WHERE id=?",(row['id'],))
            continue
        if not q:
            continue
        bid,ask,last = q
        e, p = d['entry'], d['plan']
        if row['status']=='pending':
            # Require a subsequent executable opposite quote through the resting limit.
            if (long and ask>=e) or (not long and bid<=e):
                continue
            db.execute("UPDATE orders SET status='open',filled=? WHERE id=?",(now,row['id']))
        touch = bid if long else ask
        exit_px = touch*(1-sign*SLIP)
        pnl = d['qty']*(sign*(exit_px-e)-MAKER*e-FEE*exit_px)
        reason = None
        if sign*(last-p['stop'])<=0:
            reason='stop_loss'
        elif sign*(last-p['target'])>=0:
            reason='take_profit'
        elif d['best'] is not None and sign*(d['best']-last)>=p['distance']:
            reason='trailing_stop'
        elif row['filled'] and now-row['filled']>=7200 and pnl<=0:
            reason='time_limit'
        if reason:
            db.execute("UPDATE orders SET status='closed',closed=?,exit=?,reason=?,pnl=? WHERE id=?",
                       (now,exit_px,reason,pnl,row['id']))
            continue
        if p['trail_enabled'] and sign*(last-p['activation'])>=0:
            if d['best'] is None or sign*(last-d['best'])>0:
                d['best']=last
            if d['steps']<3 and pnl>0:
                ahead=risk_exits.plan(d['side'],e,FEE,d['tick'],d['policy'],d['steps']+1)
                if sign*(p['target']-last)<=sign*(ahead['target']-p['target']):
                    d['steps']+=1
                    d['plan']=ahead
        db.execute("UPDATE orders SET data=? WHERE id=?",(json.dumps(d),row['id']))


def observe(scan, now, rules, quotes):
    age=now-scan.created_at.timestamp()
    signals=scan.data.get('signals',[])
    db.execute('INSERT INTO scans VALUES(?,?,?,?)',(scan.id,now,age,len(signals)))
    for book in BOOKS:
        held={r[0] for r in db.execute("SELECT symbol FROM orders WHERE book=? AND status IN ('open','pending')",(book,))}
        equity=SEED+db.execute('SELECT coalesce(sum(pnl),0) FROM orders WHERE book=?',(book,)).fetchone()[0]
        for s in signals:
            sym=s['symbol']
            details={'signal':s}
            reason='stale_scan' if age>30 else None
            if reason is None and sym in rules and sym in quotes:
                d,reason=candidate(s,rules[sym],equity)
                details.update(d)
                bid,ask,_=quotes[sym]
                details.update(bid=bid,ask=ask)
                if not reason and book=='filter' and d['ratio']<.03:
                    reason='lock_below_3_per_100'
                if not reason and (len(held)>=4 or sym in held):
                    reason='reserved'
                if not reason and (ask<=d['entry'] if d['side']=='Buy' else bid>=d['entry']):
                    reason='post_only_cross'
                if not reason:
                    db.execute("INSERT INTO orders(book,symbol,status,submitted,data) VALUES(?,?,'pending',?,?)",
                               (book,sym,now,json.dumps(d)))
                    held.add(sym)
                    reason='submitted'
            db.execute('INSERT INTO decisions VALUES(?,?,?,?,?,?)',
                       (scan.id,book,sym,now,reason or 'missing_quote_or_rules',json.dumps(details)))


def report():
    results={}
    for book in BOOKS:
        daily=[]
        for i in range(7):
            lo=START+i*86400
            pnl,count=db.execute('SELECT coalesce(sum(pnl),0),count(*) FROM orders WHERE book=? AND closed>=? AND closed<?',
                                 (book,lo,lo+86400)).fetchone()
            daily.append(dict(date=datetime.fromtimestamp(lo,UTC).date().isoformat(),pnl=round(pnl,4),closed=count))
        results[book]=dict(days=daily,profitable_days=sum(x['pnl']>0 for x in daily),
                           worst_day=min(x['pnl'] for x in daily),net_pnl=round(sum(x['pnl'] for x in daily),4),
                           outstanding=db.execute("SELECT count(*) FROM orders WHERE book=? AND status='open'",(book,)).fetchone()[0])
    results['observation_gaps']=db.execute('SELECT count(*) FROM gaps WHERE end>=?',(START,)).fetchone()[0]
    tmp=STATE/'report.tmp'
    tmp.write_text(json.dumps(results,indent=2))
    tmp.replace(STATE/'report.json')


def run():
    rules={}
    refreshed=0
    while time.time()<END:
        try:
            now=time.time()
            if now-refreshed>3600:
                rules=bybit.instruments()
                if not rules:
                    raise ValueError('Empty instrument list')
                refreshed=now
            since=datetime.fromtimestamp(max(START if now>=START else START-86400,now-180),UTC)
            cursor=db.execute('SELECT coalesce(max(id),0) FROM scans').fetchone()[0]
            with pg.connect() as conn:
                scans=conn.execute(text("SELECT id,created_at,data FROM sm7x_demo.bot_events WHERE kind='scan' AND user_id IS NULL AND coalesce(data->>'exchange_name','Bybit')='Bybit' AND created_at>=:t AND id>:id ORDER BY id"),
                                   dict(t=since,id=cursor)).fetchall()
            active=db.execute("SELECT count(*) FROM orders WHERE status IN ('pending','open')").fetchone()[0]
            quotes={}
            if active or any(s.data.get('signals') for s in scans):
                for r in bybit._public('/v5/market/tickers',{'category':'linear'})['list']:
                    b,a,l=(float(r.get(k) or 0) for k in ('bid1Price','ask1Price','lastPrice'))
                    if 0<b<=a and l>0:
                        quotes[r['symbol']]=(b,a,l)
            now=time.time()
            if now>=END: break
            with db:
                prev=db.execute('SELECT at FROM heartbeat').fetchone()
                if prev and now-prev[0]>20:
                    db.execute('INSERT INTO gaps VALUES(?,?)',(prev[0],now))
                # Warm-up trades cannot enter the measured portfolios.
                db.execute('DELETE FROM orders WHERE submitted<? AND ? >=?',(START,now,START))
                manage(now,quotes)
                for scan in scans:
                    if now<START or scan.created_at.timestamp()>=START:
                        observe(scan,now,rules,quotes)
                db.execute('INSERT OR REPLACE INTO heartbeat VALUES(1,?)',(now,))
            if scans: log.info('observed scan %s candidates=%s',scans[-1].id,len(scans[-1].data.get('signals',[])))
        except Exception:
            log.exception('Paper observation failed')
        time.sleep(5)
    report()


if __name__=='__main__':
    logging.basicConfig(level=logging.INFO)
    run()
