"""Transparent rule-based confluence scanner. Signals are alerts, not orders."""
from __future__ import annotations
import datetime as dt
import math
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

class _NewYorkFallback(dt.tzinfo):
    """US Eastern DST fallback for Windows installs without the optional tzdata package."""
    def _dst(self, value):
        year=value.year
        # US daylight time: second Sunday in March to first Sunday in November.
        march=dt.date(year,3,1); first_sun=8-march.weekday() if march.weekday()!=6 else 1
        second_sun=first_sun+7
        nov=dt.date(year,11,1); first_nov_sun=1+(6-nov.weekday())%7
        day=value.date()
        return dt.timedelta(hours=1) if dt.date(year,3,second_sun)<=day<dt.date(year,11,first_nov_sun) else dt.timedelta(0)
    def utcoffset(self, value): return dt.timedelta(hours=-5)+self._dst(value)
    def dst(self, value): return self._dst(value)
    def tzname(self, value): return 'EDT' if self._dst(value) else 'EST'

def _zone(name):
    try: return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        if name=='Asia/Bangkok': return dt.timezone(dt.timedelta(hours=7), 'ICT')
        if name=='America/New_York': return _NewYorkFallback()
        raise

def _atr(rows, n=14):
    if len(rows)<2: return 0.0
    tr=[]
    for i in range(1,len(rows)):
        r,p=rows[i],rows[i-1]; tr.append(max(r['high']-r['low'],abs(r['high']-p['close']),abs(r['low']-p['close'])))
    return sum(tr[-n:])/max(1,len(tr[-n:]))

def _rsi(closes, n=14):
    if len(closes)<n+1: return 50.0
    diffs=[closes[i]-closes[i-1] for i in range(len(closes)-n,len(closes))]
    gains=sum(max(0,x) for x in diffs)/n; losses=sum(max(0,-x) for x in diffs)/n
    return 100 if losses==0 else 100-100/(1+gains/losses)

def _candle_shape(r):
    span=max(r['high']-r['low'],1e-9); body=abs(r['close']-r['open'])
    return span,body,(min(r['open'],r['close'])-r['low'])/span,(r['high']-max(r['open'],r['close']))/span

def _candidate(side, h1, m15, m5, spread, cfg):
    if min(len(h1),len(m15),len(m5))<20: return None
    hp=h1[-1]; h_atr=_atr(h1); span,body,lower,upper=_candle_shape(hp)
    disp=body/max(h_atr,1e-9); wick=lower if side=='BUY' else upper
    h1_ok=disp>=cfg['h1_displacement_atr'] or wick>cfg['h1_wick_ratio_min']
    touches=0; was_touching=False
    for r in m15[-24:]:
        touching=r['low']<=hp['high'] and r['high']>=hp['low']
        if touching and not was_touching: touches+=1
        was_touching=touching
    fresh=touches<=cfg['fresh_zone_max_touches']
    # Approximate M15 volume profile using traded tick-volume bins, explicitly not order-book volume.
    recent15=m15[-32:]; vals=[]
    for r in recent15: vals.extend([r['low'],(r['high']+r['low']+r['close'])/3,r['high']])
    lo=min(vals); hi=max(vals); bins=max(5,min(24,int(math.sqrt(len(vals)))))
    hist=[0.0]*bins
    for r in recent15:
        p=(r['high']+r['low']+r['close'])/3; j=min(bins-1,int((p-lo)/max(hi-lo,1e-9)*bins)); hist[j]+=max(r.get('volume',0),1)
    hvn_index=max(range(bins),key=lambda i:hist[i]); hvn=lo+(hvn_index+.5)*(hi-lo)/bins
    last15=recent15[-1]; tol=max(_atr(recent15)*cfg['m15_equal_level_tolerance_atr'],1e-9)
    prior=recent15[-8:-1]
    if side=='BUY':
        eq=any(abs(x['low']-y['low'])<=tol for i,x in enumerate(prior) for y in prior[i+1:])
        sweep=last15['low']<min(x['low'] for x in prior) and last15['close']>min(x['low'] for x in prior)
        box=last15['low']<=hp['high'] and last15['high']>=hp['low']
    else:
        eq=any(abs(x['high']-y['high'])<=tol for i,x in enumerate(prior) for y in prior[i+1:])
        sweep=last15['high']>max(x['high'] for x in prior) and last15['close']<max(x['high'] for x in prior)
        box=last15['high']>=hp['low'] and last15['low']<=hp['high']
    p=m5[-1]; prev=m5[-2]; rng,b,lower5,upper5=_candle_shape(p); atr5=_atr(m5)
    bull=p['close']>p['open'] and p['close']>=prev['open'] and p['open']<=prev['close']
    bear=p['close']<p['open'] and p['close']<=prev['open'] and p['open']>=prev['close']
    pin=(lower5>.55 and p['close']>p['open']) if side=='BUY' else (upper5>.55 and p['close']<p['open'])
    reversal=(bull or pin) if side=='BUY' else (bear or pin)
    sweep5=p['low']<min(x['low'] for x in m5[-7:-1]) and p['close']>min(x['low'] for x in m5[-7:-1]) if side=='BUY' else p['high']>max(x['high'] for x in m5[-7:-1]) and p['close']<max(x['high'] for x in m5[-7:-1])
    candle_ok=rng>=max(3*spread,1e-9)
    # RSI divergence is additive only. Compare two local extrema, never a required gate.
    rsi_now=_rsi([x['close'] for x in m5]); rsi_old=_rsi([x['close'] for x in m5[:-7]])
    div=(p['low']<min(x['low'] for x in m5[-7:-1]) and rsi_now>rsi_old) if side=='BUY' else (p['high']>max(x['high'] for x in m5[-7:-1]) and rsi_now<rsi_old)
    hvn_ok=abs(((last15['high']+last15['low'])/2)-hvn)<=max(tol,atr5)
    score=sum([h1_ok,fresh,eq,box,hvn_ok,sweep5,reversal,candle_ok]) + int(div)
    if not (h1_ok and fresh and eq and box and hvn_ok and sweep5 and reversal and candle_ok): return None
    if side=='BUY': entry=p['close']; sl=p['low']-cfg['sl_atr_buffer']*atr5; risk=entry-sl; tp1=entry+cfg['tp1_rr']*risk; tp2=entry+cfg['tp2_rr']*risk
    else: entry=p['close']; sl=p['high']+cfg['sl_atr_buffer']*atr5; risk=sl-entry; tp1=entry-cfg['tp1_rr']*risk; tp2=entry-cfg['tp2_rr']*risk
    large=rng>cfg['max_candle_atr_multiple']*max(atr5,1e-9)
    return {"side":side,"entry_usd":entry,"sl_usd":sl,"tp1_1_5r_usd":tp1,"tp1_2r_usd":entry+(2*risk if side=='BUY' else -2*risk),"tp2_3r_usd":tp2,"score":score,"tags":{"h1_zone":h1_ok,"fresh_zone":fresh,"equal_high_low":eq,"hvn_proxy":hvn_ok,"m15_box":box,"m5_sweep":sweep5,"reversal_candle":"engulfing" if ((side=='BUY' and bull) or (side=='SELL' and bear)) else "pin_bar","rsi14_divergence":div},"candle_range_usd":rng,"atr5_usd":atr5,"wait_retrace":large,"retrace_zone_usd":[entry-rng*cfg['large_candle_retrace_max'],entry-rng*cfg['large_candle_retrace_min']] if large else None}

def scan(snapshot: dict, strategy: dict) -> list[dict]:
    candles=snapshot.get('candles',{}); rows={tf:candles.get(tf,{}).get('rows',[]) for tf in ('H1','M15','M5')}
    g=snapshot.get('gold2go',{}); spread=(g.get('spread_965') or 0)/max((g.get('spot_feed') or snapshot.get('spot_usd') or 1),1)*((snapshot.get('spot_usd') or 1)) # proxy spread translated into USD via ratio when feed available
    # InterGOLD THB spread is converted to spot-equivalent USD using the live THB/USD rate.
    fx=(snapshot.get('fx') or {}).get('usd_thb')
    if g.get('spread_965') and fx: spread=g['spread_965']/fx/(15.244/31.1034768*.965)
    out=[]
    for side in ('BUY','SELL'):
        signal=_candidate(side,rows['H1'],rows['M15'],rows['M5'],spread,strategy)
        if signal: out.append(signal)
    return out

def session_status(plan: dict, now: dt.datetime | None=None):
    now=now or dt.datetime.now(dt.timezone.utc)
    if plan.get('weekdays_only',True) and now.astimezone(_zone(plan.get('timezone','Asia/Bangkok'))).weekday()>=5: return False,None
    for s in plan.get('sessions',[]):
        local=now.astimezone(_zone(s['timezone'])); clock=local.strftime('%H:%M')
        if s['start']<=clock<s['end']: return True,s['name']
    return False,None
