"""Controlled room-filter ablation. Research only; no orders or live settings.
Same 3m cross/1h trend/15m confirmation, 1.2% stop, 1.5R exits,
maker-entry approximation, $2.50 risk, 4 slots, 120-minute hold in both arms.
All historical periods have already been inspected; none is fresh holdout.
"""
import json
from pathlib import Path
from app.bot import exit_research
from app.bot.improve_research import FIVE, PERIODS, batch, totals
from app.bot.risk_reward_research import attach_signals
from app.bot.entry_research import features, passes
from app.bot.exit_research import DAY, replay


def main():
    results = []
    for label, end in PERIODS:
        end_ms = int(end.timestamp()*1000)
        for batch_end in (end_ms-28*DAY, end_ms):
            start = batch_end-28*DAY
            raw = batch(FIVE, start, batch_end)
            if set(raw) != set(FIVE):
                raise RuntimeError('Missing symbol data; refusing incomplete comparison')
            exit_research.SYMBOLS = FIVE
            data = {}
            for symbol, d in raw.items():
                enriched = attach_signals(symbol, d)
                f = features(list(d['rows'].values()))
                data[symbol] = dict(enriched, risk_reward={t:v for t,v in enriched['risk_reward'].items()
                    if passes('confirm_15m',v[0],f.get(t))})
            for a in (start, start+14*DAY):
                for room in (True, False):
                    for slip in (.0002,.0005):
                        row = dict(period=label, start_ms=a, candidate='room_on' if room else 'room_off',
                            slippage_per_leg=slip, **replay(data,a,a+14*DAY,'cross_risk_reward_v1',slip,
                            stop_min_percent=1.2,limit_wait_minutes=3,entry_fee=.0002,
                            target_room=room,max_positions=4))
                        results.append(row)
                print('Completed',label,a,flush=True)
            del raw,data
    summary = {f'{p}@{slip}': {name:totals(results,p,name,slip) for name in ('room_on','room_off')}
               for p in ('A','B','C','ABC') for slip in (.0002,.0005)}
    output = dict(symbols=FIVE,max_positions=4,days=168,results=results,summary=summary)
    Path('../reports/room-research.json').write_text(json.dumps(output,indent=2)+'\n')
    print(json.dumps(summary,indent=2),flush=True)

if __name__=='__main__': main()
